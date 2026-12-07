"""Security acceptance matrix: positive and negative checks, each observed when it runs.

``uv run axiom security acceptance [--json PATH]`` runs every row against loopback endpoints,
temporary directories and SYNTHETIC data. It makes no call beyond 127.0.0.1, creates no cloud
resource, prints no secret and places no order. The rows are the matrix in docs/SECURITY.md:

* transport: hybrid TLS 1.3 negotiation, allowed and forbidden fallback, downgrade, hostname,
  revoked, expired and untrusted certificates, and mutual TLS for an internal workload
  (``axiom.security.pqtls``);
* identity: one-time codes, revoked and expired sessions, token storage;
* authorization: cross-tenant reads and commands, stale approvals, drafts and run plans, and the
  order-routing layer's digest binding, live default-off gates and tenant isolation;
* receipts and audit: ML-DSA-65 receipt signatures over original and altered records, the
  append-only receipt store, signed checkpoints over a truncated ledger;
* keys: envelope context binding, tamper, key-encryption-key rotation, nonce uniqueness, signing
  key rotation and a forged rotation;
* recovery: the restore drill (``axiom.api.ops``);
* incident: shutdown revokes sessions and refuses sign-in and commands, survives a restart, needs
  an explicit, recorded clear.

The HTTP rows use FastAPI's test client, so they need the development dependencies
(``uv sync`` in a checkout); they are a verification tool, not part of the served application.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from axiom.security import pqtls

Check = Callable[[], tuple[bool, str]]


@dataclass
class Row:
    area: str
    control: str
    case: str
    expected: str
    observed: str
    passed: bool


def _row(area: str, control: str, case: str, expected: str, check: Check) -> Row:
    try:
        ok, observed = check()
    except Exception as e:  # a crash is a failed row, never a silent pass
        ok, observed = False, f"error: {type(e).__name__}: {e}"
    return Row(area, control, case, expected, observed, bool(ok))


def _now() -> str:
    return datetime.now(UTC).isoformat()


# -- transport -----------------------------------------------------------------------------------
def transport_rows() -> list[Row]:
    rows = []
    for r in pqtls.run_suite():
        o = r.observed
        seen = (
            f"{o.get('version')} {o.get('group')}"
            if o.get("ok")
            else f"refused: {str(o.get('error', ''))[:120]}"
        )
        rows.append(Row("transport", r.covers, r.name, r.expected, seen, r.passed))
    return rows


# -- HTTP rows (identity, authorization, receipts, incident) ------------------------------------
class _Api:
    """A Practice API on a temporary data directory, driven through its HTTP interface."""

    def __init__(self, data_dir: Path) -> None:
        try:
            from fastapi.testclient import TestClient
        except ImportError as e:  # httpx is a development dependency
            raise RuntimeError("the HTTP rows need the development dependencies (uv sync)") from e
        from axiom.api.app import create_app
        from axiom.api.config import Settings

        self.data_dir = data_dir
        self.settings = Settings(data_dir=data_dir, worker=False)
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        self.client.__enter__()

    @property
    def svc(self) -> Any:
        return self.app.state.service

    def close(self) -> None:
        self.client.__exit__(None, None, None)
        self.svc.close()

    def code(self, email: str) -> str:
        r = self.client.post("/v1/auth/request-code", json={"email": email})
        if r.status_code != 200:
            raise RuntimeError(f"request-code {r.status_code}: {r.text[:200]}")
        msg = self.client.get(
            "/v1/dev/mailbox", params={"email": email, "ticket": r.json()["demo_ticket"]}
        )
        m = re.search(r"\b(\d{6})\b", msg.json()["message"]["body"])
        if m is None:
            raise RuntimeError("no code in the demo mailbox")
        return m.group(1)

    def sign_in(self, email: str) -> dict[str, str]:
        r = self.client.post("/v1/auth/verify", json={"email": email, "code": self.code(email)})
        if r.status_code != 200:
            raise RuntimeError(f"verify {r.status_code}: {r.text[:200]}")
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def get(self, path: str, h: dict[str, str] | None = None) -> Any:
        return self.client.get(path, headers=h or {})

    def post(
        self, path: str, h: dict[str, str] | None = None, body: dict[str, Any] | None = None
    ) -> Any:
        return self.client.post(path, headers=h or {}, json=body or {})


def _status_is(fn: Callable[[], Any], status: int) -> Check:
    def check() -> tuple[bool, str]:
        r = fn()
        return r.status_code == status, _code(r)

    return check


def _drill_check(fn: Callable[[Path], str], d: Path) -> Check:
    def check() -> tuple[bool, str]:
        return True, str(fn(d))[:200]  # a failing drill scenario raises AssertionError

    return check


def _code(r: Any) -> str:
    try:
        return f"{r.status_code} {r.json()['error']['code']}"
    except (ValueError, KeyError, TypeError):
        return str(r.status_code)


def _account(api: _Api, h: dict[str, str]) -> dict[str, str]:
    """Sample portfolio, a consented 50%/55% review-first rule and one pending proposal."""
    api.post("/v1/practice/sample", h)
    d = api.post("/v1/ask", h, {"message": "Keep my US fund at 50% and rebalance above 55%"}).json()
    draft = d["facts"]["draft_id"]
    r = api.post(
        "/v1/rules/consent", h, {"draft_id": draft, "approval": "REVIEW_FIRST", "confirm": True}
    )
    if r.status_code != 200:
        raise RuntimeError(f"consent {_code(r)}")
    ev = api.post("/v1/rules/drift-us/evaluate", h).json()
    cash = api.post("/v1/ask", h, {"message": "What would you do with the cash?"}).json()
    return {
        "draft": draft,
        "decision": ev["decision"]["decision_id"],
        "receipt": cash["receipts"][0],
    }


def http_rows(work: Path) -> list[Row]:
    api = _Api(work / "api")
    rows: list[Row] = []
    add = rows.append
    try:
        # identity ---------------------------------------------------------------------------
        email = "matrix-a@example.com"
        code = api.code(email)
        first = api.post("/v1/auth/verify", body={"email": email, "code": code})
        again = api.post("/v1/auth/verify", body={"email": email, "code": code})
        add(
            _row(
                "identity",
                "one-time code hygiene",
                "the same sign-in code used twice",
                "second use refused (401)",
                lambda: (
                    first.status_code == 200 and again.status_code == 401,
                    f"first {first.status_code}; second {_code(again)}",
                ),
            )
        )
        ha = {"Authorization": f"Bearer {first.json()['token']}"}
        token_a = first.json()["token"]
        a = _account(api, ha)

        hb = api.sign_in("matrix-b@example.com")
        api.post("/v1/practice/sample", hb)
        h_other = api.sign_in(email)  # a second session for A, to revoke
        api.post("/v1/auth/logout", h_other)
        add(
            _row(
                "identity",
                "revoked credentials",
                "a signed-out session token",
                "refused (401); other sessions unaffected",
                lambda: (
                    api.get("/v1/portfolio", h_other).status_code == 401
                    and api.get("/v1/portfolio", ha).status_code == 200,
                    f"revoked {_code(api.get('/v1/portfolio', h_other))}; "
                    f"other session {api.get('/v1/portfolio', ha).status_code}",
                ),
            )
        )

        h_exp = api.sign_in(email)
        digest = hashlib.sha256(h_exp["Authorization"].removeprefix("Bearer ").encode()).hexdigest()
        with api.svc.lock:
            api.svc.store.conn.execute(
                "UPDATE sessions SET expires_at=? WHERE token_digest=?",
                ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), digest),
            )
        add(
            _row(
                "identity",
                "session lifetime",
                "a session past its expiry time",
                "refused (401)",
                lambda: (
                    api.get("/v1/portfolio", h_exp).status_code == 401,
                    f"{_code(api.get('/v1/portfolio', h_exp))}",
                ),
            )
        )

        def token_storage() -> tuple[bool, str]:
            blob = b"".join(p.read_bytes() for p in (work / "api").glob("product.sqlite*"))
            raw = token_a.encode() in blob
            stored = api.svc.store.conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE token_digest=?",
                (hashlib.sha256(token_a.encode()).hexdigest(),),
            ).fetchone()[0]
            return (
                not raw and stored == 1,
                f"raw token in database files: {raw}; SHA-256 digest rows: {stored}",
            )

        add(
            _row(
                "identity",
                "secret storage",
                "session token at rest",
                "only a SHA-256 digest is stored",
                token_storage,
            )
        )

        # authorization: cross-tenant ----------------------------------------------------------
        probes = [
            ("read another user's receipt", lambda: api.get(f"/v1/receipts/{a['receipt']}", hb)),
            ("read another user's decision", lambda: api.get(f"/v1/decisions/{a['decision']}", hb)),
            (
                "approve another user's proposal",
                lambda: api.post(f"/v1/proposals/{a['decision']}/approve", hb, {"confirm": True}),
            ),
            (
                "consent with another user's draft",
                lambda: api.post(
                    "/v1/rules/consent",
                    hb,
                    {"draft_id": a["draft"], "approval": "REVIEW_FIRST", "confirm": True},
                ),
            ),
        ]
        for case, fn in probes:
            add(
                _row(
                    "authorization",
                    "tenant isolation",
                    case,
                    "indistinguishable from missing (404)",
                    _status_is(fn, 404),
                )
            )
        add(
            _row(
                "authorization",
                "tenant isolation",
                "owner reads the same receipt",
                "200, integrity VERIFIED",
                lambda: (
                    (r := api.get(f"/v1/receipts/{a['receipt']}", ha)).status_code == 200
                    and r.json()["integrity"] == "VERIFIED",
                    f"{r.status_code} {r.json().get('integrity')}",
                ),
            )
        )

        # authorization: stale approvals and plans --------------------------------------------
        wrong = "0" * 64
        add(
            _row(
                "authorization",
                "stale authorization",
                "approval bound to a different order-sheet digest",
                "refused (409 SHEET_MISMATCH); proposal still awaiting approval",
                lambda: (
                    (
                        r := api.post(
                            f"/v1/proposals/{a['decision']}/approve",
                            ha,
                            {"confirm": True, "sheet_digest": wrong},
                        )
                    ).status_code
                    == 409
                    and "SHEET_MISMATCH" in _code(r)
                    and api.get("/v1/orders", ha).json()["orders"] == [],
                    _code(r),
                ),
            )
        )

        hc = api.sign_in("matrix-c@example.com")
        api.post("/v1/practice/sample", hc)
        d1 = api.post(
            "/v1/ask", hc, {"message": "Keep my US fund at 50% and rebalance above 55%"}
        ).json()
        d2 = api.post(
            "/v1/ask", hc, {"message": "Keep my US fund at 52% and rebalance above 56%"}
        ).json()
        api.post(
            "/v1/rules/consent",
            hc,
            {"draft_id": d2["facts"]["draft_id"], "approval": "REVIEW_FIRST", "confirm": True},
        )
        add(
            _row(
                "authorization",
                "stale authorization",
                "consent to a draft made before the rule changed",
                "refused (409 DRAFT_OUTDATED)",
                lambda: (
                    (
                        r := api.post(
                            "/v1/rules/consent",
                            hc,
                            {
                                "draft_id": d1["facts"]["draft_id"],
                                "approval": "REVIEW_FIRST",
                                "confirm": True,
                            },
                        )
                    ).status_code
                    == 409
                    and "DRAFT_OUTDATED" in _code(r),
                    _code(r),
                ),
            )
        )
        plan = api.post(
            "/v1/ask", hc, {"message": "Run it in Practice and show me next week"}
        ).json()
        run_id = next(
            x["body"]["run_id"] for x in plan["actions"] if x["kind"] == "START_PRACTICE_RUN"
        )
        api.post("/v1/practice/advance", hc, {"sessions": 1})
        add(
            _row(
                "authorization",
                "stale authorization",
                "start a Practice run planned before the clock moved",
                "refused (409 RUN_OUTDATED)",
                lambda: (
                    (
                        r := api.post("/v1/practice/run", hc, {"run_id": run_id, "confirm": True})
                    ).status_code
                    == 409
                    and "RUN_OUTDATED" in _code(r),
                    f"run {run_id}: {_code(r)}",
                ),
            )
        )
        api.post("/v1/practice/advance", ha, {"sessions": 2})
        add(
            _row(
                "authorization",
                "stale authorization",
                "approve a proposal after it expired",
                "refused (409 PROPOSAL_NOT_ACTIONABLE, EXPIRED)",
                lambda: (
                    (
                        r := api.post(
                            f"/v1/proposals/{a['decision']}/approve", ha, {"confirm": True}
                        )
                    ).status_code
                    == 409
                    and "EXPIRED" in r.text,
                    f"{_code(r)}: {r.json()['error']['message']}",
                ),
            )
        )

        # receipts at rest -----------------------------------------------------------------------
        def receipt_store() -> tuple[bool, str]:
            conn = sqlite3.connect(work / "api" / "product.sqlite")
            try:
                try:
                    conn.execute(
                        "UPDATE receipts SET body = body WHERE receipt_id=?", (a["receipt"],)
                    )
                    refused = False
                except sqlite3.DatabaseError as e:
                    refused = "append-only" in str(e)
                # someone with file access bypasses the trigger: the read-back check still catches it
                conn.execute("DROP TRIGGER receipts_append_only_update")
                conn.execute(
                    "UPDATE receipts SET body = replace(body, '0', '1') WHERE receipt_id=?",
                    (a["receipt"],),
                )
                conn.commit()
            finally:
                conn.close()
            r = api.get(f"/v1/receipts/{a['receipt']}", ha)
            return (
                refused and r.json()["integrity"] == "MISMATCH",
                f"UPDATE refused by trigger: {refused}; after a direct file edit the read-back says "
                f"{r.json()['integrity']}",
            )

        add(
            _row(
                "receipts",
                "altered receipt",
                "stored receipt changed in place",
                "UPDATE refused; a file-level edit reads back as MISMATCH",
                receipt_store,
            )
        )

        # incident shutdown ----------------------------------------------------------------------
        from axiom.api import ops

        opened = ops.incident(
            work / "api", "open", reason="acceptance matrix drill", actor="acceptance"
        )
        add(
            _row(
                "incident",
                "incident shutdown",
                "operator opens an incident",
                "every session revoked, autoplay stopped, commands and sign-in refused (503)",
                lambda: (
                    (p := api.get("/v1/portfolio", ha)).status_code == 503
                    and (s := api.post("/v1/auth/request-code", body={"email": email})).status_code
                    == 503
                    and opened["sessions_revoked"] >= 3,
                    f"sessions revoked {opened['sessions_revoked']}; portfolio {_code(p)}; sign-in {_code(s)}",
                ),
            )
        )
        add(
            _row(
                "incident",
                "incident shutdown",
                "background engine during an incident",
                "does no work",
                lambda: ((t := api.svc.worker_tick()) == {"incident": True}, json.dumps(t)),
            )
        )
        api.close()
        api = _Api(work / "api")  # restart on the same data directory
        add(
            _row(
                "incident",
                "incident shutdown",
                "service restarted during the incident",
                "still shut down",
                lambda: (
                    (hj := api.get("/v1/health").json())["status"] == "incident",
                    f"health status {hj['status']}; incident {hj['engine']['incident']}",
                ),
            )
        )
        no_reason = ops_refused(
            lambda: ops.incident(work / "api", "clear", reason=" ", actor="acceptance")
        )
        add(
            _row(
                "incident",
                "incident shutdown",
                "clear without a reason",
                "refused",
                lambda: (no_reason, "refused" if no_reason else "accepted"),
            )
        )
        ops.incident(work / "api", "clear", reason="drill complete", actor="acceptance")
        add(
            _row(
                "incident",
                "incident shutdown",
                "after an explicit, recorded clear",
                "old sessions stay revoked (401); a fresh sign-in works; both events logged",
                lambda: (
                    (old := api.get("/v1/portfolio", ha)).status_code == 401
                    and api.get("/v1/portfolio", api.sign_in(email)).status_code == 200
                    and [e["kind"] for e in ops.incident(work / "api", "status")["log"]]
                    == ["OPEN", "CLEAR"],
                    f"old session {_code(old)}; new session 200; log OPEN, CLEAR",
                ),
            )
        )
    finally:
        api.close()
    return rows


def ops_refused(fn: Callable[[], Any]) -> bool:
    from axiom.api.ops import OpsError

    try:
        fn()
    except OpsError:
        return True
    return False


# -- audit checkpoints, signatures and keys -------------------------------------------------------
def signing_rows(work: Path) -> list[Row]:
    from axiom.security.audit import CheckpointStore, checkpoint_ledger, verify_ledger
    from axiom.security.signing import (
        KeyRecord,
        KeyRegistry,
        LocalMLDSA65Signer,
        SignatureError,
        sign_receipt,
        verify_receipt,
    )

    rows: list[Row] = []
    signer = LocalMLDSA65Signer()
    reg = KeyRegistry.start(signer, _now())
    receipt = {
        "receipt": "rcpt-example",
        "kind": "practice-fill",
        "quantity": "7",
        "price_usd": "16.00",
        "fee_cad": "0.30",
        "evidence": "SIMULATED",
    }
    env = sign_receipt(signer, receipt)
    rows.append(
        _row(
            "receipts",
            "receipt signature (ML-DSA-65)",
            "original receipt",
            "verifies",
            lambda: (
                verify_receipt(reg, receipt, env),
                f"verified; signature {len(env['signature']) // 2} bytes",
            ),
        )
    )
    altered = receipt | {"fee_cad": "0.03"}
    rows.append(
        _row(
            "receipts",
            "altered receipt",
            "one field changed after signing",
            "signature check fails",
            lambda: (not verify_receipt(reg, altered, env), "refused"),
        )
    )

    def truncation() -> tuple[bool, str]:
        src = work / "api" / "ledger.sqlite"
        copy = work / "ledger-copy.sqlite"
        s_conn, d_conn = sqlite3.connect(src), sqlite3.connect(copy)
        try:
            s_conn.backup(d_conn)
            d_conn.execute("PRAGMA journal_mode=DELETE")
        finally:
            d_conn.close()
            s_conn.close()
        store = CheckpointStore(work / "checkpoints.jsonl")
        cp = checkpoint_ledger(copy, store, signer, "practice", _now())
        ok_before = verify_ledger(copy, store, reg, signer.key_id, "practice")
        conn = sqlite3.connect(copy)
        conn.execute("DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events)")
        conn.commit()
        conn.close()
        try:
            verify_ledger(copy, store, reg, signer.key_id, "practice")
            return False, "truncation not detected"
        except SignatureError as e:
            return (
                cp is not None and ok_before == 1,
                f"checkpoint at seq {cp.last_seq if cp else '?'} verified; "
                f"after deleting the newest event: {e}",
            )

    rows.append(
        _row(
            "receipts",
            "audit checkpoint (ML-DSA-65)",
            "newest ledger event deleted",
            "signed checkpoint detects the truncation",
            truncation,
        )
    )

    new = LocalMLDSA65Signer()
    reg2 = KeyRegistry.from_json(reg.to_json())
    reg2.rotate(signer, new, _now())
    env_new = sign_receipt(new, receipt)
    rows.append(
        _row(
            "keys",
            "signing key rotation",
            "receipt signed by the rotated key",
            "verifies through the lineage from the pinned root",
            lambda: (
                verify_receipt(reg2, receipt, env_new) and _verifies(reg2, signer.key_id),
                "lineage verified; receipt verified",
            ),
        )
    )
    rogue = LocalMLDSA65Signer()
    forged = KeyRegistry.from_json(reg.to_json())
    rec = KeyRecord(
        rogue.key_id,
        "ML-DSA-65",
        rogue.public_key_pem(),
        _now(),
        signer.key_id,
        rogue.sign(b"not a rotation").hex(),
    )
    forged.records.append(rec)
    rows.append(
        _row(
            "keys",
            "signing key rotation",
            "rotation record not signed by the current key",
            "lineage refused",
            lambda: (not _verifies(forged, signer.key_id), "refused"),
        )
    )
    rows.append(
        _row(
            "keys",
            "signing key rotation",
            "verifier pinned to a different root key",
            "lineage refused",
            lambda: (not _verifies(reg2, rogue.key_id), "refused"),
        )
    )
    return rows


def _verifies(reg: Any, root: str) -> bool:
    from axiom.security.signing import SignatureError

    try:
        reg.verify(root)
    except SignatureError:
        return False
    return True


def envelope_rows() -> list[Row]:
    from axiom.security.envelope import EnvelopeError, LocalKeyProvider, open_envelope, rewrap, seal

    rows: list[Row] = []
    kek = LocalKeyProvider.generate("kek-demo-1")
    ctx_a = {
        "tenant": "tenant-a",
        "environment": "demo",
        "purpose": "broker-token",
        "record": "conn-1",
    }
    ctx_b = ctx_a | {"tenant": "tenant-b"}
    secret = b"synthetic broker token (not a real credential)"
    env = seal(kek, secret, ctx_a)

    def refused(fn: Callable[[], Any]) -> bool:
        try:
            fn()
        except EnvelopeError:
            return True
        return False

    rows.append(
        _row(
            "keys",
            "envelope encryption (AES-256-GCM)",
            "open with the record's own context",
            "plaintext returned",
            lambda: (open_envelope(kek, env, ctx_a) == secret, "opened"),
        )
    )
    rows.append(
        _row(
            "keys",
            "tenant/environment boundary",
            "open tenant A's record as tenant B",
            "refused",
            lambda: (refused(lambda: open_envelope(kek, env, ctx_b)), "refused"),
        )
    )
    forged_ctx = type(env)(
        env.version, env.kek_id, env.wrapped_key, env.nonce, env.ciphertext, ctx_b
    )
    rows.append(
        _row(
            "keys",
            "tenant/environment boundary",
            "stored context rewritten to tenant B",
            "refused (tag check)",
            lambda: (refused(lambda: open_envelope(kek, forged_ctx, ctx_b)), "refused"),
        )
    )
    ct = bytearray(base64.b64decode(env.ciphertext))
    ct[0] ^= 1
    tampered = type(env)(
        env.version,
        env.kek_id,
        env.wrapped_key,
        env.nonce,
        base64.b64encode(bytes(ct)).decode(),
        env.context,
    )
    rows.append(
        _row(
            "keys",
            "envelope encryption (AES-256-GCM)",
            "one ciphertext bit flipped",
            "refused",
            lambda: (refused(lambda: open_envelope(kek, tampered, ctx_a)), "refused"),
        )
    )
    kek2 = LocalKeyProvider.generate("kek-demo-2")
    rotated = rewrap(kek, kek2, env)
    rows.append(
        _row(
            "keys",
            "key-encryption-key rotation",
            "re-wrapped under the new key",
            "opens with the new key, not the old; ciphertext unchanged",
            lambda: (
                open_envelope(kek2, rotated, ctx_a) == secret
                and refused(lambda: open_envelope(kek, rotated, ctx_a))
                and rotated.ciphertext == env.ciphertext,
                "new key opens; old key refused",
            ),
        )
    )
    nonces = {seal(kek, b"x", ctx_a).nonce for _ in range(1000)}
    rows.append(
        _row(
            "keys",
            "envelope encryption (AES-256-GCM)",
            "1,000 seals",
            "1,000 distinct data keys and nonces",
            lambda: (len(nonces) == 1000, f"{len(nonces)} distinct nonces"),
        )
    )
    return rows


def routing_rows(work: Path) -> list[Row]:
    from axiom.routing import drill

    rows = []
    for fn, area, control in (
        (drill.approval_bound_to_digest, "authorization", "stale authorization (order routing)"),
        (
            drill.snapshot_change_requires_new_proposal,
            "authorization",
            "stale authorization (order routing)",
        ),
        (drill.mode_and_tenant_isolation, "authorization", "tenant isolation (order routing)"),
        (drill.live_off_by_default, "authorization", "live trading off by default"),
        (drill.kill_switch_blocks_all, "incident", "kill switch at the submit boundary"),
    ):
        d = work / "routing" / fn.__name__
        d.mkdir(parents=True)
        rows.append(
            _row(
                area,
                control,
                fn.__name__.replace("_", " "),
                "drill scenario passes",
                _drill_check(fn, d),
            )
        )
    return rows


def recovery_rows(work: Path) -> list[Row]:
    from axiom.api import ops

    return [
        Row("recovery", "backup and restore", s.name, s.expected, s.observed[:220], s.passed)
        for s in ops.restore_drill(work / "restore")
    ]


def run_matrix(transport: bool = True) -> list[Row]:
    with tempfile.TemporaryDirectory(prefix="foldmark-security-") as tmp:
        work = Path(tmp)
        rows = transport_rows() if transport else []
        rows += http_rows(work)
        rows += signing_rows(work)
        rows += envelope_rows()
        rows += routing_rows(work)
        rows += recovery_rows(work)
        shutil.rmtree(work, ignore_errors=True)
    order = {a: i for i, a in enumerate(AREAS)}
    return sorted(rows, key=lambda r: order.get(r.area, len(order)))  # stable within an area


AREAS = ("transport", "identity", "authorization", "receipts", "keys", "recovery", "incident")


def render(rows: list[Row]) -> str:
    import ssl

    out = [f"security acceptance matrix (loopback, SYNTHETIC; interpreter {ssl.OPENSSL_VERSION})"]
    area = ""
    for r in rows:
        if r.area != area:
            area = r.area
            out.append(f"-- {area}")
        out.append(
            f"{'PASS' if r.passed else 'FAIL'}  {r.control} | {r.case}: expected {r.expected}; {r.observed}"
        )
    ok = sum(r.passed for r in rows)
    out.append(f"security acceptance: {ok}/{len(rows)} rows passed")
    return "\n".join(out)


def markdown(rows: list[Row]) -> str:
    """The matrix as a Markdown table (docs/evidence/g3/security-acceptance.md)."""

    def cell(text: str) -> str:
        return text.replace("|", "/").replace("\n", " ")

    out = ["| Area | Control | Case | Expected | Observed | Result |", "|---|---|---|---|---|---|"]
    for r in rows:
        out.append(
            f"| {r.area} | {cell(r.control)} | {cell(r.case)} | {cell(r.expected)} | "
            f"{cell(r.observed)} | {'PASS' if r.passed else 'FAIL'} |"
        )
    return "\n".join(out)


def as_json(rows: list[Row]) -> str:
    return json.dumps(
        {
            "generated_at": _now(),
            "rows": [asdict(r) for r in rows],
            "passed": sum(r.passed for r in rows),
            "total": len(rows),
        },
        indent=2,
    )
