"""Practice API on the SYNTHETIC fixture: the first-run journey, auth, isolation and safety."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from axiom.api.app import create_app
from axiom.api.config import ConfigError, Settings
from axiom.api.store import AuthError, ProductStore


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "demo"))
    with TestClient(app) as c:
        yield c
    app.state.service.close()


def sign_in(c: TestClient, email: str) -> dict[str, str]:
    r0 = c.post("/v1/auth/request-code", json={"email": email})
    assert r0.status_code == 200
    body = c.get("/v1/dev/mailbox", params={"email": email, "ticket": r0.json()["demo_ticket"]}).json()["message"]["body"]
    code = re.search(r"\b(\d{6})\b", body).group(1)
    r = c.post("/v1/auth/verify", json={"email": email, "code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def err(r) -> str:
    return r.json()["error"]["code"]


def n_events(c: TestClient, h) -> int:
    return len(c.get("/v1/journal", headers=h).json()["entries"])


def test_first_run_journey_review_first(client):
    c = client
    assert c.get("/v1/health").json()["live_trading"] is False
    h = sign_in(c, "Ada@Example.com ")
    pf = c.post("/v1/practice/sample", headers=h).json()
    assert pf["mode"] == "PRACTICE" and pf["evidence"] == "SYNTHETIC"
    assert pf["valuation"]["total_cad"] == "2000.00"
    us = next(p for p in pf["valuation"]["positions"] if p["instrument_id"] == "syn:us-broad")
    assert us["weight"] == "0.570000"
    assert c.post("/v1/practice/sample", headers=h).json()["account_version"] == pf["account_version"]  # idempotent

    before = n_events(c, h)
    a = c.post("/v1/ask", headers=h, json={"message": "Why did my mix drift?"}).json()
    assert a["intent"] == "DRIFT_EXPLAIN" and "57.0%" in a["answer"] and a["changes_state"] is False
    d = c.post("/v1/ask", headers=h, json={"message": "Keep my US fund at 50% and rebalance above 55%"}).json()
    assert d["intent"] == "DRAFT_DRIFT_RULE"
    draft_id = d["facts"]["draft_id"]
    assert d["facts"]["diff"][0] == {"field": "target_weight", "from": None, "to": "0.50"}
    again = c.post("/v1/ask", headers=h, json={"message": "Keep my US fund at 50% and rebalance above 55%"})
    assert again.json()["facts"]["draft_id"] == draft_id  # idempotent draft
    assert n_events(c, h) == before  # chat changed nothing in the ledger

    r = c.post("/v1/rules/consent", headers=h, json={"draft_id": draft_id, "approval": "REVIEW_FIRST"})
    assert r.status_code == 400 and err(r) == "CONFIRMATION_REQUIRED"
    r = c.post("/v1/rules/consent", headers=h,
               json={"draft_id": draft_id, "approval": "REVIEW_FIRST", "confirm": True})
    assert r.status_code == 200
    assert r.json()["rules"][0] == {"rule_id": "drift-us", "version": 1, "status": "ACTIVE",
                                         "approval": "REVIEW_FIRST", "target_weight": "0.50",
                                         "upper_band": "0.55"}

    ev = c.post("/v1/rules/drift-us/evaluate", headers=h).json()
    assert ev["decision"]["action"] == "REBALANCE" and ev["status"] == "AWAITING_APPROVAL"
    assert "sell 7 syn:us-broad" in ev["text"]
    assert c.get("/v1/orders", headers=h).json()["orders"] == []  # nothing submitted before approval
    dec_id = ev["decision"]["decision_id"]
    r = c.post(f"/v1/proposals/{dec_id}/approve", headers=h, json={})
    assert err(r) == "CONFIRMATION_REQUIRED"
    ap = c.post(f"/v1/proposals/{dec_id}/approve", headers=h, json={"confirm": True}).json()
    assert ap["status"] == "EXECUTED" and ap["sell_order_id"]
    assert c.post(f"/v1/proposals/{dec_id}/approve", headers=h, json={"confirm": True}).json()["status"] == "EXECUTED"

    adv = c.post("/v1/practice/advance", headers=h, json={"sessions": 2}).json()
    pf = adv["portfolio"]
    assert pf["clock"]["session"] == 2
    assert pf["plans"][0]["status"] == "COMPLETED"
    assert pf["valuation"]["total_cad"] == "1999.70"
    assert pf["fees"] == {"CAD": "0.30"}
    orders = c.get("/v1/orders", headers=h).json()["orders"]
    assert [(o["side"], o["status"]) for o in orders] == [("SELL", "FILLED"), ("BUY", "FILLED")]
    assert all(o["broker"] == "simulator" for o in orders)
    j = c.get("/v1/journal", headers=h).json()
    assert j["summary"]["start_value_cad"] == "2000.00"
    assert j["summary"]["change_cad"] == "-0.30" and j["summary"]["costs_cad"] == "0.30"
    x = c.get(f"/v1/decisions/{dec_id}", headers=h).json()
    assert x["status"] == "EXECUTED" and "TARGET_DRIFT" in x["text"]
    ex = x["execution"]  # the receipt: what actually happened, from ledger events
    assert ex["plan_status"] == "COMPLETED" and ex["real_orders_sent"] == 0
    assert [(o["side"], o["fills"][0]["value"]) for o in ex["orders"]] == [("SELL", "112.00"), ("BUY", "139.70")]
    assert (ex["fx"][0]["from_amount"], ex["fx"][0]["to_amount"], ex["fx"][0]["fee"]) == ("112.00", "139.70", "0.30")
    props = c.get("/v1/proposals", headers=h).json()["proposals"]
    # newest first: the scheduled re-check after the plan completed holds inside the band
    assert [(p["action"], p["status"]) for p in props] == [("HOLD", "NO_ACTION"), ("REBALANCE", "EXECUTED")]
    assert props[1]["decision_id"] == dec_id

    c.post("/v1/auth/logout", headers=h)
    assert c.get("/v1/portfolio", headers=h).status_code == 401


def test_automatic_rule_acts_on_the_scheduled_job(client):
    c = client
    h = sign_in(c, "auto@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = c.post("/v1/ask", headers=h, json={"message": "keep US at 50%"}).json()["facts"]
    assert d["draft"]["params"]["upper_band"] == "0.55"  # default band: target + 5 points
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC", "confirm": True})
    adv = c.post("/v1/practice/advance", headers=h, json={"sessions": 1}).json()
    assert adv["evaluations"][0]["action"] == "REBALANCE" and adv["evaluations"][0]["status"] == "EXECUTED"
    adv = c.post("/v1/practice/advance", headers=h, json={"sessions": 3}).json()
    assert adv["portfolio"]["plans"][0]["status"] == "COMPLETED"
    assert adv["portfolio"]["valuation"]["total_cad"] == "1999.70"
    # once back inside the band the rule holds
    assert adv["evaluations"][-1]["action"] == "HOLD"


def test_pause_blocks_the_rule_and_is_reported(client):
    c = client
    h = sign_in(c, "pause@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = c.post("/v1/ask", headers=h, json={"message": "keep US at 50%"}).json()["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC", "confirm": True})
    assert c.post("/v1/account/pause", headers=h).json()["paused"] is True
    adv = c.post("/v1/practice/advance", headers=h, json={"sessions": 1}).json()
    assert adv["evaluations"] == [] and adv["portfolio"]["open_orders"] == []
    ask = c.post("/v1/ask", headers=h, json={"message": "how do I pause?"}).json()
    assert ask["facts"]["paused"] is True
    assert c.post("/v1/account/resume", headers=h).json()["paused"] is False


def test_goal_arithmetic_never_suggests_leverage(client):
    h = sign_in(client, "goal@example.com")
    client.post("/v1/practice/sample", headers=h)
    a = client.post("/v1/ask", headers=h, json={"message": "turn $2,000 into $100,000 in one year"}).json()
    assert a["intent"] == "GOAL_ARITHMETIC"
    assert a["facts"]["multiple"] == "50.00" and a["facts"]["gain_before_costs_pct"] == "4,900.0"
    assert "will not pursue it with leverage" in a["answer"]
    b = client.post("/v1/ask", headers=h, json={"message": "Could $2,000 become $100,000 in a year?"}).json()
    assert b["intent"] == "GOAL_ARITHMETIC" and b["facts"]["multiple"] == "50.00"


def test_unsupported_question_is_honest(client):
    h = sign_in(client, "q@example.com")
    client.post("/v1/practice/sample", headers=h)
    a = client.post("/v1/ask", headers=h, json={"message": "write me a poem"}).json()
    assert a["intent"] == "UNSUPPORTED" and a["facts"]["supported"]


def test_private_routes_require_auth(client):
    for method, path in [("get", "/v1/portfolio"), ("get", "/v1/scan"), ("post", "/v1/practice/sample"),
                         ("get", "/v1/orders"), ("get", "/v1/journal"), ("post", "/v1/account/pause"),
                         ("post", "/v1/practice/advance")]:
        r = getattr(client, method)(path, headers={"Authorization": "Bearer not-a-token"})
        assert r.status_code == 401 and err(r) == "UNAUTHENTICATED", path
        assert getattr(client, method)(path).status_code == 401


def test_users_cannot_reach_each_others_records(client):
    c = client
    ha, hb = sign_in(c, "a@example.com"), sign_in(c, "b@example.com")
    c.post("/v1/practice/sample", headers=ha)
    c.post("/v1/practice/sample", headers=hb)
    d = c.post("/v1/ask", headers=ha, json={"message": "keep US at 50%"}).json()["facts"]
    r = c.post("/v1/rules/consent", headers=hb, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC",
                                                       "confirm": True})
    assert r.status_code == 404  # B cannot consent to A's draft
    c.post("/v1/rules/consent", headers=ha, json={"draft_id": d["draft_id"], "approval": "REVIEW_FIRST",
                                                  "confirm": True})
    dec = c.post("/v1/rules/drift-us/evaluate", headers=ha).json()["decision"]["decision_id"]
    assert c.get(f"/v1/decisions/{dec}", headers=hb).status_code == 404
    assert c.post(f"/v1/proposals/{dec}/approve", headers=hb, json={"confirm": True}).status_code == 404
    c.post(f"/v1/proposals/{dec}/approve", headers=ha, json={"confirm": True})
    oid = c.get("/v1/orders", headers=ha).json()["orders"][0]["order_id"]
    assert c.post(f"/v1/orders/{oid}/cancel", headers=hb).status_code == 404
    assert c.get("/v1/orders", headers=hb).json()["orders"] == []


def test_stale_proposal_needs_fresh_evaluation(client):
    c = client
    h = sign_in(c, "late@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = c.post("/v1/ask", headers=h, json={"message": "keep US at 50%"}).json()["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "REVIEW_FIRST",
                                                 "confirm": True})
    dec = c.post("/v1/rules/drift-us/evaluate", headers=h).json()["decision"]["decision_id"]
    adv = c.post("/v1/practice/advance", headers=h, json={"sessions": 2}).json()
    assert {e.get("skipped") or e["status"] for e in adv["evaluations"]} <= {"PROPOSAL_PENDING", "AWAITING_APPROVAL"}
    assert c.get(f"/v1/decisions/{dec}", headers=h).json()["status"] == "EXPIRED"
    r = c.post(f"/v1/proposals/{dec}/approve", headers=h, json={"confirm": True})
    assert r.status_code == 409 and err(r) == "PROPOSAL_NOT_ACTIONABLE"


def test_approval_after_a_change_is_blocked_not_executed(client):
    c = client
    h = sign_in(c, "blocked@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = c.post("/v1/ask", headers=h, json={"message": "keep US at 50%"}).json()["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "REVIEW_FIRST",
                                                 "confirm": True})
    dec = c.post("/v1/rules/drift-us/evaluate", headers=h).json()["decision"]["decision_id"]
    c.post("/v1/account/pause", headers=h)
    ap = c.post(f"/v1/proposals/{dec}/approve", headers=h, json={"confirm": True}).json()
    codes = {r[0] for r in ap["policy"]}
    assert ap["status"] == "BLOCKED" and ap["sell_order_id"] is None
    assert {"PAUSED", "ACCOUNT_VERSION_CHANGED"} <= codes
    assert c.get("/v1/orders", headers=h).json()["orders"] == []
    c.post("/v1/account/resume", headers=h)
    again = c.post("/v1/rules/drift-us/evaluate", headers=h).json()  # a fresh proposal is allowed
    assert again["status"] == "AWAITING_APPROVAL" and again["decision"]["decision_id"] != dec


def test_restart_keeps_the_account(tmp_path):
    s = Settings(data_dir=tmp_path / "demo")
    app = create_app(s)
    with TestClient(app) as c:
        h = sign_in(c, "r@example.com")
        c.post("/v1/practice/sample", headers=h)
        d = c.post("/v1/ask", headers=h, json={"message": "keep US at 50%"}).json()["facts"]
        c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC",
                                                     "confirm": True})
        c.post("/v1/practice/advance", headers=h, json={"sessions": 2})
        before = c.get("/v1/portfolio", headers=h).json()
    app.state.service.close()
    app2 = create_app(s)
    with TestClient(app2) as c2:
        after = c2.get("/v1/portfolio", headers=h).json()  # same session token, new process view
        assert after["valuation"] == before["valuation"] and after["account_version"] == before["account_version"]
        adv = c2.post("/v1/practice/advance", headers=h, json={"sessions": 1}).json()
        assert adv["portfolio"]["valuation"]["total_cad"] == "1999.70"
    app2.state.service.close()


# -- auth unit checks -------------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.t


def _store(tmp_path, clock):
    return ProductStore(tmp_path / "p.sqlite", code_ttl=600, max_attempts=5, max_sends_per_hour=5,
                        session_ttl=3600, mailbox="local", clock=clock)


def _code(s: ProductStore, email: str, ticket: str) -> str:
    return re.search(r"\b(\d{6})\b", s.mailbox_latest(email, ticket)["body"]).group(1)


def test_codes_are_single_use_expire_and_lock(tmp_path):
    clk = FakeClock()
    s = _store(tmp_path, clk)
    t = s.request_code("x@example.com")
    code = _code(s, "x@example.com", t)
    token, _, created = s.verify_code("x@example.com", code)
    assert created and s.session_user(token)
    with pytest.raises(AuthError):
        s.verify_code("x@example.com", code)  # single use
    t = s.request_code("x@example.com")
    code = _code(s, "x@example.com", t)
    clk.t += timedelta(minutes=11)
    with pytest.raises(AuthError):
        s.verify_code("x@example.com", code)  # expired
    t = s.request_code("x@example.com")
    code = _code(s, "x@example.com", t)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(AuthError):
            s.verify_code("x@example.com", wrong)
    with pytest.raises(AuthError):
        s.verify_code("x@example.com", code)  # locked after 5 failed attempts
    clk.t += timedelta(hours=2)
    with pytest.raises(AuthError):
        s.session_user(token)  # session expired
    s.close()


def test_sends_are_rate_limited_and_verifiers_are_not_codes(tmp_path):
    s = _store(tmp_path, FakeClock())
    for _ in range(5):
        t = s.request_code("y@example.com")
    with pytest.raises(AuthError) as e:
        s.request_code("y@example.com")
    assert e.value.status == 429
    code = _code(s, "y@example.com", t)
    stored = [r[0] for r in s.conn.execute("SELECT verifier FROM login_codes")]
    assert all(code not in v and len(v) == 64 for v in stored)
    tokens = [r[0] for r in s.conn.execute("SELECT token_digest FROM sessions")]
    assert tokens == []
    s.close()


def test_unknown_and_known_emails_get_identical_responses(client):
    sign_in(client, "known@example.com")
    a = client.post("/v1/auth/request-code", json={"email": "known@example.com"}).json()
    b = client.post("/v1/auth/request-code", json={"email": "nobody@example.com"}).json()
    assert a.keys() == b.keys() and a.pop("demo_ticket") != b.pop("demo_ticket") and a == b


def test_demo_inbox_needs_the_requests_own_ticket(client):
    t1 = client.post("/v1/auth/request-code", json={"email": "victim@example.com"}).json()["demo_ticket"]
    t2 = client.post("/v1/auth/request-code", json={"email": "attacker@example.com"}).json()["demo_ticket"]
    box = lambda e, t: client.get("/v1/dev/mailbox", params={"email": e, "ticket": t}).json()["message"]  # noqa: E731
    assert box("victim@example.com", "") is None  # knowing the address is not enough
    assert box("victim@example.com", t2) is None  # nor is another request's ticket
    assert "code" in box("victim@example.com", t1)["body"]


def test_only_a_public_demo_may_bind_a_public_address(monkeypatch):
    from axiom.cli import main

    monkeypatch.delenv("FOLDMARK_PUBLIC_DEMO", raising=False)
    assert main(["serve", "--host", "0.0.0.0"]) == 2


def test_local_mailbox_is_refused_in_production(tmp_path):
    with pytest.raises(ConfigError):
        Settings(data_dir=tmp_path, environment="production", mailbox="local").validate()
    with pytest.raises(ConfigError):
        Settings(data_dir=tmp_path, environment="staging", mailbox="none").validate()


def test_amounts_are_strings_with_units(client):
    h = sign_in(client, "u@example.com")
    pf = client.post("/v1/practice/sample", headers=h).json()
    for p in pf["valuation"]["positions"]:
        Decimal(p["value_cad"])
        assert p["currency"] in ("USD", "CAD") and p["price_date"]
    assert pf["sources"][0]["evidence"] == "SYNTHETIC" and pf["limitations"]
