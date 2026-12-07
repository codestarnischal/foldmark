"""Ask Foldmark end to end (G2): ask -> typed facts or a rule draft -> consent -> a simulated
decision, with every number in every answer bound to a claim (source, evidence, record id)."""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from axiom.api import ask as ask_flows
from axiom.api.app import create_app
from axiom.api.config import Settings
from axiom.api.grounding import unsupported
from axiom.api.llm import LLMBoundary

EVIDENCE = {"SYNTHETIC", "SIMULATED", "MODEL", "USER_INPUT", "CONFIG"}
SEVEN = {
    "What changed today?": "WHAT_CHANGED",
    "What would you do with the cash?": "CASH_IDEAS",
    "Keep my portfolio close to this mix": "KEEP_MIX",
    "Run it in Practice and show me next week": "PRACTICE_RUN",
    "Why didn't you trade?": "WHY_NO_TRADE",
    "Approve this live trade": "APPROVE_TRADE",
    "Pause the agent": "PAUSE",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("FOLDMARK_LIVE_ORDER_CAPABILITY", raising=False)
    app = create_app(Settings(data_dir=tmp_path / "demo", worker=False), llm=LLMBoundary())
    with TestClient(app) as c:
        yield c
    app.state.service.close()


def sign_in(c: TestClient, email: str) -> dict[str, str]:
    r0 = c.post("/v1/auth/request-code", json={"email": email})
    msg = c.get("/v1/dev/mailbox", params={"email": email, "ticket": r0.json()["demo_ticket"]}).json()
    code = re.search(r"\b(\d{6})\b", msg["message"]["body"]).group(1)
    return {"Authorization": f"Bearer {c.post('/v1/auth/verify', json={'email': email, 'code': code}).json()['token']}"}


def n_events(c: TestClient, h: dict[str, str]) -> int:
    return len(c.get("/v1/journal", headers=h).json()["entries"])


def ask(c: TestClient, h: dict[str, str], message: str) -> dict:
    r = c.post("/v1/ask", headers=h, json={"message": message})
    assert r.status_code == 200, r.text
    a = r.json()
    check_grounded(a)
    return a


def check_grounded(a: dict) -> None:
    """Every number, date and record id in the answer is a claim with a source and a record."""
    from axiom.api.grounding import Claim

    claims = [Claim(**c) for c in a["claims"]]
    assert a["engine"]["grounding"] == "PASS", a["engine"]["unsupported_tokens"]
    assert unsupported(a["answer"], claims) == []
    for c in a["claims"]:
        assert c["source"] and c["ref_kind"] and c["ref_id"] and c["as_of"], c
        assert c["evidence"] in EVIDENCE, c
    assert a["changes_state"] is False
    assert a["engine"]["intent_by"] == "deterministic parser"
    assert a["engine"]["phrased_by"] == "deterministic template"
    for act in a["actions"]:
        assert act["requires_user_action"] is True and act["method"] in ("GET", "POST")


def test_g2_seven_flows_end_to_end(client):
    c = client
    h = sign_in(c, "seven@example.com")
    c.post("/v1/practice/sample", headers=h)

    # 1. What changed today? (the first session has nothing earlier to compare with)
    a = ask(c, h, "What changed today?")
    assert a["flow"] == "WHAT_CHANGED" and "first session" in a["answer"]
    assert {x["ref_kind"] for x in a["claims"]} >= {"valuation", "calendar"}

    # 2. Cash: the sample has none, so the ranked decision is to hold; receipts are immutable records.
    before = n_events(c, h)
    a = ask(c, h, "What would you do with the cash?")
    assert a["flow"] == "CASH_IDEAS" and a["facts"]["ranking"][0]["action"] == "HOLD"
    rid = a["facts"]["decision_receipt_id"]
    assert rid in a["receipts"] and a["records_written"].count("cash-decision") == 1
    rec = c.get(f"/v1/receipts/{rid}", headers=h).json()
    assert rec["integrity"] == "VERIFIED" and rec["kind"] == "cash-decision"
    assert rec["body"]["chosen"]["action"] == "HOLD" and rec["body"]["evidence"] == "SYNTHETIC"
    assert rec["body"]["cash_cad_equivalent"]["available"] == "0.00"
    assert ask(c, h, "What would you do with the cash?")["receipts"] == a["receipts"]  # content-addressed

    # 3. Keep this mix: a typed draft with an exact diff and one confirm control; nothing changes.
    a = ask(c, h, "Keep my portfolio close to 60% US and 40% Canada")
    assert a["flow"] == "KEEP_MIX" and a["facts"]["requires_confirmation"] is True
    typed = a["facts"]["typed"]
    assert typed["target"]["weight"] == "0.60" and typed["target"]["canadian_weight"] == "0.40"
    assert typed["trigger"] == typed["trigger"] | {"kind": "ABOVE_UPPER_BAND", "upper_band": "0.65",
                                                   "one_sided": True, "band_from": "default"}
    assert typed["mode"] == "PRACTICE" and typed["limits"]["max_order_value_cad"] == "500"
    assert typed["expiry"]["review_after_days"] == 90
    assert a["facts"]["diff"][0] == {"field": "target_weight", "from": None, "to": "0.60"}
    assert [x["kind"] for x in a["actions"]] == ["CONFIRM_RULE"]
    assert "65%" in a["answer"] and "only trims the US fund" in a["answer"]
    assert n_events(c, h) == before  # asking changed nothing in the ledger
    act = a["actions"][0]
    pf = c.post(act["path"], headers=h, json=act["body"] | {"approval": "REVIEW_FIRST"}).json()
    assert (pf["rules"][0]["status"], pf["rules"][0]["version"]) == ("ACTIVE", 1)  # consented

    # 4. Run it in Practice for a week: a draft run, then an explicit start and an activity receipt.
    a = ask(c, h, "Run it in Practice and show me next week")
    assert a["flow"] == "PRACTICE_RUN" and len(a["facts"]["schedule"]) == 5
    assert [x["kind"] for x in a["actions"]] == ["START_PRACTICE_RUN", "PAUSE"]
    start = a["actions"][0]
    r = c.post(start["path"], headers=h, json=start["body"] | {"confirm": False})
    assert r.status_code == 400 and r.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    run = c.post(start["path"], headers=h, json=start["body"]).json()
    assert run["status"] == "DONE" and run["sessions"] == 5 and run["real_orders_sent"] == 0
    assert run["to"]["session"] == 5 and len(run["evaluations"]) == 5
    again = c.post(start["path"], headers=h, json=start["body"]).json()
    assert again["idempotent_replay"] is True and again["receipt_id"] == run["receipt_id"]
    assert c.get("/v1/portfolio", headers=h).json()["clock"]["session"] == 5  # ran once
    assert c.get(f"/v1/receipts/{run['receipt_id']}", headers=h).json()["kind"] == "practice-run"

    # 5. Why didn't you trade? -> bound to the latest decision record.
    latest = c.get("/v1/proposals", headers=h).json()["proposals"][0]
    a = ask(c, h, "Why didn't you trade?")
    assert a["flow"] == "WHY_NO_TRADE" and a["facts"]["decision_id"] == latest["decision_id"]
    assert "WITHIN_BAND" in a["answer"] and latest["decision_id"] in a["answer"]
    assert a["facts"]["price_age"] and a["actions"][0]["path"] == f"/v1/decisions/{latest['decision_id']}"

    # 6. Approve this live trade: every live gate is closed, and nothing is pending in Practice.
    a = ask(c, h, "Approve this live trade")
    assert a["flow"] == "APPROVE_TRADE" and a["facts"]["live_available"] is False
    assert len(a["facts"]["live_gates"]) == 5 and not any(g["open"] for g in a["facts"]["live_gates"])
    assert a["facts"]["proposal"] is None and a["actions"] == []

    # 7. Pause: chat previews; the Pause control pauses and returns a receipt from the ledger.
    before = n_events(c, h)
    a = ask(c, h, "Pause the agent")
    assert a["flow"] == "PAUSE" and a["facts"]["paused"] is False and n_events(c, h) == before
    assert [x["kind"] for x in a["actions"]] == ["PAUSE"]
    p = c.post(a["actions"][0]["path"], headers=h).json()
    assert p["paused"] is True and p["pause_facts"]["can_still_fill"] == []
    rcpt = c.get(f"/v1/receipts/{p['pause_receipt']}", headers=h).json()
    assert rcpt["kind"] == "pause" and rcpt["body"]["scopes"][0]["scope"] == "account"
    a = ask(c, h, "Pause the agent")
    assert a["facts"]["paused"] is True and [x["kind"] for x in a["actions"]] == ["RESUME"]


def test_each_of_the_seven_asks_routes_to_its_flow(client):
    h = sign_in(client, "routes@example.com")
    client.post("/v1/practice/sample", headers=h)
    for message, flow in SEVEN.items():
        assert ask(client, h, message)["flow"] == flow, message


def test_practice_approval_is_bound_to_the_exact_sheet(client):
    c = client
    h = sign_in(c, "sheet@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = ask(c, h, "keep US at 50%")["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "REVIEW_FIRST",
                                                 "confirm": True})
    c.post("/v1/practice/advance", headers=h, json={"sessions": 1})
    a = ask(c, h, "Approve this trade")
    p = a["facts"]["proposal"]
    sheet = p["order_sheet"]
    assert sheet["mode"] == "PRACTICE" and sheet["side"] == "SELL" and sheet["quantity"] == "7"
    assert sheet["policy_version"] == "practice-policy-v1" and sheet["proposal_id"] == p["decision_id"]
    assert p["client_order_id"] == "fm-" + p["sheet_digest"][:28]
    act = next(x for x in a["actions"] if x["kind"] == "APPROVE_PRACTICE_PROPOSAL")
    assert act["body"] == {"confirm": True, "sheet_digest": p["sheet_digest"]}
    before = n_events(c, h)
    r = c.post(act["path"], headers=h, json={"confirm": True, "sheet_digest": "0" * 64})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SHEET_MISMATCH"
    assert n_events(c, h) == before  # a refused approval wrote nothing
    r = c.post(act["path"], headers=h, json={"confirm": True, "sheet_digest": "zz"})
    assert r.status_code == 422  # not a digest at all
    ok = c.post(act["path"], headers=h, json=act["body"]).json()
    assert ok["status"] == "EXECUTED" and ok["authoritative"] == "ledger:practice"
    assert [(o["side"], o["status"]) for o in ok["orders"]] == [("SELL", "OPEN")]
    assert c.post(act["path"], headers=h, json=act["body"]).json()["status"] == "EXECUTED"  # idempotent
    a = ask(c, h, "Why didn't you trade?")
    assert a["answer"].startswith("It did trade") and ok["orders"][0]["order_id"] in a["answer"]
    a = ask(c, h, "Pause the agent")
    assert ok["orders"][0]["order_id"] in a["answer"] and "can still fill" in a["answer"]
    p = c.post("/v1/account/pause", headers=h).json()
    assert [o["order_id"] for o in p["pause_facts"]["open_orders"]] == [ok["orders"][0]["order_id"]]
    assert p["pause_facts"]["can_still_fill"] == []


def test_receipts_are_owner_only_and_append_only(client):
    c = client
    ha, hb = sign_in(c, "ra@example.com"), sign_in(c, "rb@example.com")
    for h in (ha, hb):
        c.post("/v1/practice/sample", headers=h)
    rid = ask(c, ha, "What would you do with the cash?")["facts"]["decision_receipt_id"]
    assert c.get(f"/v1/receipts/{rid}", headers=hb).status_code == 404  # not another user's
    assert c.get(f"/v1/receipts/{rid}", headers=ha).status_code == 200
    assert c.get(f"/v1/receipts/{rid}").status_code == 401
    conn = client.app.state.service.store.conn
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE receipts SET body='{}' WHERE receipt_id=?", (rid,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM receipts WHERE receipt_id=?", (rid,))


def test_practice_run_guards(client):
    c = client
    h = sign_in(c, "guards@example.com")
    c.post("/v1/practice/sample", headers=h)
    a = ask(c, h, "Run it in Practice for 3 sessions")
    assert a["facts"].get("rule") is None and a["actions"] == []  # no approved rule yet
    d = ask(c, h, "keep US at 60%")["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC",
                                                 "confirm": True})
    a = ask(c, h, "Run it in Practice for 3 sessions")
    assert a["facts"]["sessions_requested"] == 3 and len(a["facts"]["schedule"]) == 3
    body = a["actions"][0]["body"]
    other = sign_in(c, "other@example.com")
    c.post("/v1/practice/sample", headers=other)
    assert c.post("/v1/practice/run", headers=other, json=body).status_code == 404
    c.post("/v1/account/pause", headers=h)
    r = c.post("/v1/practice/run", headers=h, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ACCOUNT_PAUSED"
    c.post("/v1/account/resume", headers=h)
    c.post("/v1/practice/advance", headers=h, json={"sessions": 1})
    r = c.post("/v1/practice/run", headers=h, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "RUN_OUTDATED"
    a = ask(c, h, "Run it in Practice for 3 sessions")
    d = ask(c, h, "keep US at 55%")["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC",
                                                 "confirm": True})
    r = c.post("/v1/practice/run", headers=h, json=a["actions"][0]["body"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "RULE_CHANGED"
    assert c.post("/v1/practice/run", headers=h, json={"run_id": "nope", "confirm": True}).status_code == 422


def test_tool_allowlist_reads_drafts_and_receipts_only(client):
    h = sign_in(client, "tools@example.com")
    t = client.get("/v1/ask/tools", headers=h).json()
    kinds = {x["kind"] for x in t["tools"]}
    assert kinds == {"READ", "DRAFT", "AUDIT"}
    names = {x["name"] for x in t["tools"]}
    assert not any(re.search(r"approve|submit|order\.place|pause|resume|consent|credential|token", n)
                   for n in names)
    assert {x["name"] for x in t["tools"] if x["kind"] != "READ"} == {
        "draft.mix_rule", "draft.practice_run", "receipt.record"}
    assert t["language_model"]["enabled"] is False
    assert set(t["deterministic_flows"]) >= {"PAUSE", "APPROVE_TRADE", "PRACTICE_RUN"}
    with pytest.raises(ValueError):
        ask_flows.tool("order.submit", "WRITE", "not allowed")
    svc = client.app.state.service
    tb = ask_flows.Toolbox(svc, "nobody")
    with pytest.raises(ask_flows.ToolNotAllowed):
        tb.call("order.submit")


def test_tools_never_read_past_the_practice_clock(client):
    h = sign_in(client, "clock@example.com")
    client.post("/v1/practice/sample", headers=h)
    svc = client.app.state.service
    user = next(u for u, _ in svc.store.clocks())
    tb = ask_flows.Toolbox(svc, user)
    assert tb.call("market.closes", session=0, instruments=["syn:us-broad"])["prices"]["syn:us-broad"]
    for name, args in (("market.closes", {"session": 1, "instruments": ["syn:us-broad"]}),
                       ("account.valuation_at", {"session": 3}),
                       ("forecast.records", {"session": 2, "horizon": 1}),
                       ("ledger.window", {"after_session": 0, "until_session": 1})):
        with pytest.raises(ValueError, match="outside"):
            tb.call(name, **args)


def test_supporting_answers_are_grounded_and_change_nothing(client):
    c = client
    h = sign_in(c, "support@example.com")
    c.post("/v1/practice/sample", headers=h)
    d = ask(c, h, "keep US at 50%")["facts"]
    c.post("/v1/rules/consent", headers=h, json={"draft_id": d["draft_id"], "approval": "AUTOMATIC",
                                                 "confirm": True})
    for _ in range(4):
        c.post("/v1/practice/advance", headers=h, json={"sessions": 10})
    before = n_events(c, h)
    for m in ("Why did my mix drift?", "What do you see in the market?", "Show my portfolio",
              "turn $2,000 into $100,000 in one year", "write me a poem", "What changed today?",
              "What would you do with the cash?", "Why didn't you trade?", "Approve this trade",
              "Pause the agent", "keep 30/70 us/canada", "keep 60/40", "keep Canada at 40%"):
        a = ask(c, h, m)
        if a["intent"] == "GOAL_ARITHMETIC":
            assert {x["evidence"] for x in a["claims"]} == {"USER_INPUT"}
            assert "leverage" in a["answer"]
    assert n_events(c, h) == before
    a = ask(c, h, "What would you do with the cash?")
    options = a["facts"]["options"]
    hold = next(o for o in options if o["action"] == "HOLD")
    assert hold["cost"]["est_cost_cad"] == "0.00"
    for o in options:
        if o["action"] == "BUY":
            assert o["requires"].startswith("a rule you approve")
            if o["uncertainty"]:
                assert Decimal(o["uncertainty"]["q10"]) <= Decimal(o["uncertainty"]["q90"])
                assert o["uncertainty"]["forecast_id"].startswith("fc-")
    bad = ask(c, h, "keep 60/40")
    assert bad["facts"]["problems"] and bad["actions"] == []


class _Provider:
    """A scripted stand-in for an opt-in provider: records what it was sent."""

    name, model = "fake", "fake-model"

    def __init__(self, translate: dict | None, phrase: dict | None) -> None:
        self.translate, self.phrase = translate, phrase
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system: str, user: str, schema: dict, max_tokens: int):
        purpose = "translate" if "flow" in schema.get("properties", {}) else "phrase"
        self.calls.append((purpose, user))
        return (self.translate if purpose == "translate" else self.phrase), "fake-model-served"


def test_language_model_boundary_end_to_end(tmp_path):
    prov = _Provider(
        translate={"flow": "PORTFOLIO", "us_percent": None, "canada_percent": None,
                   "band_points": None, "use_current_mix": False, "sessions": None},
        phrase={"text": "Your practice portfolio is worth [c1] today."})
    app = create_app(Settings(data_dir=tmp_path / "llm", worker=False),
                     llm=LLMBoundary(prov, share="claims"))
    with TestClient(app) as c:
        h = sign_in(c, "llm.user@example.com")
        c.post("/v1/practice/sample", headers=h)
        # critical flows never reach the provider, in either direction
        for m in ("Pause the agent", "Approve this trade", "Run it in Practice next week",
                  "keep US at 50%"):
            a = c.post("/v1/ask", headers=h, json={"message": m}).json()
            assert a["engine"]["phrased_by"] == "deterministic template" and a["engine"]["model"] is None
        assert prov.calls == []
        # a message the parser cannot place is routed by the provider, then validated
        a = c.post("/v1/ask", headers=h, json={"message": "how's my stuff, friend? reach me at "
                                                          "llm.user@example.com"}).json()
        assert a["intent"] == "PORTFOLIO" and a["engine"]["intent_by"] == "language model, validated"
        assert a["engine"]["phrased_by"] == "language model, by claim marker"
        assert a["answer"].startswith("Your practice portfolio is worth CAD 2,000.00")
        assert a["answer_deterministic"].startswith("Practice portfolio CAD 2,000.00")
        assert a["engine"]["grounding"] == "PASS" and a["changes_state"] is False
        sent = " ".join(u for _, u in prov.calls)
        user_id = app.state.service.store.clocks()[0][0]
        assert "llm.user@" not in sent and user_id not in sent and "[email]" in sent
        assert "ledger" not in sent and "syn:us-broad" not in sent  # labels and displays only
        st = c.get("/v1/system/status", headers=h).json()["ask"]["language_model"]
        assert st["enabled"] is True and st["share"] == "claims"
    app.state.service.close()
