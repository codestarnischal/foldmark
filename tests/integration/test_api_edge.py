"""Edge-facing behaviour: cache headers, redacted access logs, the demo inbox method, task TLS."""

from __future__ import annotations

import io
import json
import logging
import stat
import sys
from datetime import UTC, datetime

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from axiom.api import logs
from axiom.api.app import create_app
from axiom.api.config import Settings
from axiom.security.workload_tls import ephemeral_server_cert


@pytest.fixture
def restore_foldmark_logger():
    root = logging.getLogger("foldmark")
    saved = (root.handlers[:], root.level, root.propagate)
    yield
    root.handlers[:], root.level, root.propagate = saved


@pytest.fixture
def web_client(tmp_path):
    web = tmp_path / "web"
    (web / "_expo" / "static" / "js" / "web").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>Foldmark</title>")
    (web / "_expo" / "static" / "js" / "web" / "index-0123abcd.js").write_text("console.log(1)")
    app = create_app(Settings(data_dir=tmp_path / "data", worker=False, web_dir=web))
    with TestClient(app) as c:
        yield c
    app.state.service.close()


def test_private_api_responses_are_never_stored(web_client):
    for path in ("/v1/health", "/v1/portfolio", "/v1/does-not-exist"):
        r = web_client.get(path)
        assert r.headers["cache-control"] == "no-store", path
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"
    r = web_client.post("/v1/auth/request-code", json={"email": "edge@example.com"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"


def test_hashed_bundles_are_immutable_and_the_page_revalidates(web_client):
    r = web_client.get("/_expo/static/js/web/index-0123abcd.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    missing = web_client.get("/_expo/static/js/web/index-ffffffff.js")
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-cache"
    for path in ("/", "/index.html"):
        page = web_client.get(path)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache", path


def test_demo_inbox_takes_its_ticket_in_the_body_only(web_client):
    email = "inbox@example.com"
    ticket = web_client.post("/v1/auth/request-code", json={"email": email}).json()["demo_ticket"]
    url_form = web_client.get("/v1/dev/mailbox", params={"email": email, "ticket": ticket})
    # The URL form is gone (404 from the web mount, 405 without it), so no log can hold a ticket.
    assert url_form.status_code in (404, 405) and "message" not in url_form.text
    msg = web_client.post("/v1/dev/mailbox", json={"email": email, "ticket": ticket}).json()
    assert "code" in msg["message"]["body"].lower()
    assert web_client.post("/v1/dev/mailbox", json={"email": email}).json()["message"] is None


def test_access_log_has_no_query_string_email_or_ticket(web_client, restore_foldmark_logger):
    out = io.StringIO()
    logs.configure(json_lines=True, stream=out)
    web_client.get("/v1/health", params={"email": "who@example.com", "ticket": "T0pS3cret"})
    web_client.get("/v1/portfolio", headers={"Authorization": "Bearer abc.def-ghi"})
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    access = [rec for rec in lines if rec["logger"] == "foldmark.access"]
    assert [(rec["method"], rec["path"], rec["status"]) for rec in access] == [
        ("GET", "/v1/health", 200),
        ("GET", "/v1/portfolio", 401),
    ]
    assert all("?" not in rec["path"] for rec in access)
    text = out.getvalue()
    for leaked in ("who@example.com", "T0pS3cret", "ticket=", "abc.def-ghi"):
        assert leaked not in text, leaked


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Authorization: Bearer eyJ.abc-123", "Authorization: Bearer [redacted]"),
        ("sent to jane.doe+x@example.co.uk", "sent to [email]"),
        (
            "GET /v1/dev/mailbox?email=x&ticket=AbC_123",
            "GET /v1/dev/mailbox?email=x&ticket=[redacted]",
        ),
        ('{"code": "123456", "ok": 1}', '{"code": "[redacted]", "ok": 1}'),
        ("password=hunter2 api_key: sk-123", "password=[redacted] api_key: [redacted]"),
        ("decision dec-42 held: price 101.25 CAD", "decision dec-42 held: price 101.25 CAD"),
    ],
)
def test_redaction(raw, expected):
    assert logs.redact(raw) == expected


def test_formatter_redacts_exception_text_and_stays_json(restore_foldmark_logger):
    out = io.StringIO()
    log = logs.configure(json_lines=True, stream=out).getChild("test")
    try:
        raise RuntimeError("token=abcdef for ops@example.com")
    except RuntimeError:
        log.exception("failure for %s", "user@example.com")
    rec = json.loads(out.getvalue())
    assert rec["message"] == "failure for [email]"
    assert "abcdef" not in rec["exception"] and "ops@example.com" not in rec["exception"]
    out2 = io.StringIO()
    logs.configure(json_lines=False, stream=out2).getChild("t").info("code=999999")
    assert out2.getvalue().rstrip().endswith("code=[redacted]")


def test_ephemeral_task_certificate(tmp_path):
    key_path, cert_path = ephemeral_server_cert(tmp_path / "tls", days=7)
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    pub = cert.public_key()
    assert isinstance(pub, ec.EllipticCurvePublicKey) and pub.curve.name == "secp256r1"
    sans = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in sans.get_values_for_type(x509.DNSName)
    assert [str(ip) for ip in sans.get_values_for_type(x509.IPAddress)] == ["127.0.0.1"]
    assert 6 <= (cert.not_valid_after_utc - datetime.now(UTC)).days <= 7
    with pytest.raises(ValueError):
        ephemeral_server_cert(tmp_path / "bad", days=0)
    first = key_path.read_bytes()
    again, _ = ephemeral_server_cert(tmp_path / "tls")
    assert again == key_path and again.read_bytes() != first  # a new key on every start


def test_serve_passes_the_task_certificate_and_disables_uvicorn_access_log(
    tmp_path, monkeypatch, restore_foldmark_logger
):
    import uvicorn

    from axiom import cli

    seen: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv("FOLDMARK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FOLDMARK_WORKER", "0")
    monkeypatch.setenv("FOLDMARK_WEB_DIR", "")
    monkeypatch.setenv("FOLDMARK_LOG_FORMAT", "json")
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert cli.main(["serve", "--tls-self-signed"]) == 0
    assert seen["access_log"] is False and seen["host"] == "127.0.0.1"
    key, cert = str(seen["ssl_keyfile"]), str(seen["ssl_certfile"])
    assert key.endswith("task-key.pem") and cert.endswith("task-cert.pem")
    seen.clear()
    assert cli.main(["serve"]) == 0
    assert seen["ssl_keyfile"] is None and seen["ssl_certfile"] is None
