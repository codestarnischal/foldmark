"""Incident shutdown, signed backup and restore, workload mTLS and the security acceptance matrix."""

from __future__ import annotations

import json
import re
import sqlite3
import ssl

import pytest
from fastapi.testclient import TestClient

from axiom.api import ops
from axiom.api.app import create_app
from axiom.api.config import Settings
from axiom.security import acceptance, pqtls
from axiom.security.signing import KeyRegistry, LocalMLDSA65Signer

needs_hybrid = pytest.mark.skipif(
    not pqtls.openssl_supports_hybrid(), reason=f"{ssl.OPENSSL_VERSION} lacks X25519MLKEM768"
)


def sign_in(c: TestClient, email: str) -> dict[str, str]:
    r0 = c.post("/v1/auth/request-code", json={"email": email})
    assert r0.status_code == 200, r0.text
    body = c.post(
        "/v1/dev/mailbox", json={"email": email, "ticket": r0.json()["demo_ticket"]}
    ).json()
    code = re.search(r"\b(\d{6})\b", body["message"]["body"]).group(1)
    r = c.post("/v1/auth/verify", json={"email": email, "code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_incident_shutdown_revokes_refuses_survives_restart_and_needs_a_recorded_clear(tmp_path):
    data = tmp_path / "demo"
    app = create_app(Settings(data_dir=data, worker=False))
    with TestClient(app) as c:
        h = sign_in(c, "ada@example.com")
        assert c.post("/v1/practice/sample", headers=h).status_code == 200
        assert (
            c.post(
                "/v1/practice/autoplay", headers=h, json={"enabled": True, "interval_seconds": 5}
            ).status_code
            == 200
        )
        opened = ops.incident(
            data, "open", reason="suspected credential leak (drill)", actor="operator-1"
        )
        assert opened["sessions_revoked"] == 1 and opened["autoplay_stopped"] == 1
        r = c.get("/v1/portfolio", headers=h)
        assert r.status_code == 503 and r.json()["error"]["code"] == "INCIDENT_SHUTDOWN"
        assert "unchanged" in r.json()["error"]["message"]
        r = c.post("/v1/auth/request-code", json={"email": "bob@example.com"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "INCIDENT_SHUTDOWN"
        health = c.get("/v1/health").json()
        assert health["status"] == "incident" and health["engine"]["incident"]["open"] is True
        assert "reason" not in health["engine"]["incident"]  # the operator's reason is not public
        assert app.state.service.worker_tick() == {"incident": True}
        with pytest.raises(ops.OpsError, match="already open"):
            ops.incident(data, "open", reason="again", actor="operator-1")
    app.state.service.close()

    app2 = create_app(Settings(data_dir=data, worker=False))  # restart: still shut down
    with TestClient(app2) as c:
        assert c.get("/v1/health").json()["status"] == "incident"
        with pytest.raises(ops.OpsError, match="reason"):
            ops.incident(data, "clear", reason="  ", actor="operator-1")
        ops.incident(data, "clear", reason="keys rotated; sessions reissued", actor="operator-2")
        assert c.get("/v1/portfolio", headers=h).status_code == 401  # revoked sessions stay revoked
        h2 = sign_in(c, "ada@example.com")
        assert c.get("/v1/portfolio", headers=h2).status_code == 200  # account unchanged
        with pytest.raises(ops.OpsError, match="no incident"):
            ops.incident(data, "clear", reason="again", actor="operator-2")
    app2.state.service.close()

    log = ops.incident(data, "status")["log"]
    assert [(e["kind"], e["actor"]) for e in log] == [
        ("OPEN", "operator-1"),
        ("CLEAR", "operator-2"),
    ]
    conn = sqlite3.connect(data / "product.sqlite")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM incident_events")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE incident_events SET reason = 'edited'")
    conn.close()


def test_backup_restore_round_trip_and_refusals(tmp_path):
    steps = ops.restore_drill(tmp_path)
    failures = [(s.name, s.observed) for s in steps if not s.passed]
    assert not failures, failures
    assert len(steps) == 7


def test_backup_cli_keygen_backup_and_restore(tmp_path, capsys):
    from axiom.cli import main

    data = tmp_path / "data"
    app = create_app(Settings(data_dir=data, worker=False))
    with TestClient(app) as c:
        h = sign_in(c, "ada@example.com")
        c.post("/v1/practice/sample", headers=h)
    app.state.service.close()
    keys = tmp_path / "keys"
    assert main(["ops", "keygen", "--out", str(keys)]) == 0
    root = re.search(r"pinned root key id: (\S+)", capsys.readouterr().out).group(1)
    assert (keys / "backup-signing.key").stat().st_mode & 0o077 == 0
    assert main(["ops", "keygen", "--out", str(keys)]) == 1  # never overwrites a key
    assert (
        main(
            [
                "ops",
                "backup",
                "--data-dir",
                str(data),
                "--out",
                str(tmp_path / "bk"),
                "--signing-key",
                str(keys / "backup-signing.key"),
            ]
        )
        == 0
    )
    manifest = json.loads((tmp_path / "bk" / "manifest.json").read_text())
    assert manifest["algorithm"] == "ML-DSA-65" and set(manifest["files"]) == set(ops.DB_FILES)
    assert (
        main(
            [
                "ops",
                "restore",
                "--backup",
                str(tmp_path / "bk"),
                "--data-dir",
                str(tmp_path / "new"),
                "--registry",
                str(keys / "key-registry.json"),
                "--pinned-root",
                root,
            ]
        )
        == 0
    )
    assert '"status": "RESTORED"' in capsys.readouterr().out
    other = LocalMLDSA65Signer()  # a verifier pinned to some other root refuses the backup
    with pytest.raises(ops.OpsError, match="signing key refused"):
        ops.restore(tmp_path / "bk", tmp_path / "new2", KeyRegistry.start(other, "t"), other.key_id)
    assert not (tmp_path / "new2").exists()


@needs_hybrid
def test_workload_mtls_and_downgrade_scenarios():
    names = {
        "TLS 1.2-only client refused on a hybrid-only link",
        "internal mTLS: workload certificate accepted",
        "internal mTLS: missing workload certificate refused",
        "internal mTLS: revoked workload certificate refused",
    }
    results = pqtls.run_suite(tuple(s for s in pqtls.SCENARIOS if s.name in names))
    assert {r.name for r in results} == names
    assert all(r.passed for r in results), [(r.name, r.observed) for r in results if not r.passed]
    ok = next(r for r in results if r.name == "internal mTLS: workload certificate accepted")
    assert ok.server["client_subject"] == pqtls.WORKER_NAME and ok.observed["group"] == pqtls.HYBRID


@needs_hybrid
def test_refusals_reach_the_client_under_load(tmp_path):
    """Regression: under CPU load the server's close used to reset the connection before the
    client read the certificate_revoked alert (35 of 80 runs failed at 8 concurrent runs). The
    server now half-closes and drains first, and the OpenSSL group configs are written atomically.
    """
    from concurrent.futures import ThreadPoolExecutor

    names = (
        "internal mTLS: revoked workload certificate refused",
        "classical-only client refused by hybrid-only server",
    )
    scenarios = [s for s in pqtls.SCENARIOS if s.name in names] * 8
    pki = pqtls.make_test_pki(tmp_path)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda sc: pqtls.run_scenario(sc, pki, tmp_path), scenarios))
    failed = [(r.name, r.observed.get("error")) for r in results if not r.passed]
    assert not failed, failed
    revoked = [r for r in results if r.name == names[0]]
    assert all("revoked" in str(r.observed["error"]).lower() for r in revoked)


@needs_hybrid
def test_security_acceptance_matrix_every_row_passes():
    rows = acceptance.run_matrix()
    failures = [(r.area, r.case, r.observed) for r in rows if not r.passed]
    assert not failures, failures
    areas = {r.area for r in rows}
    assert areas == set(acceptance.AREAS)
    assert len(rows) >= 50
    cases = " ".join(r.case for r in rows)
    for needle in (
        "hybrid negotiated",
        "wrong hostname",
        "revoked",
        "another user's",
        "expired",
        "rotated key",
        "restore",
        "incident",
    ):
        assert needle in cases, needle
