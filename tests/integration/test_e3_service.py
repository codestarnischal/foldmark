"""E3 through the service and API: the rules job after a crash, restart catch-up, autoplay, the
background worker thread, fail-closed halt, forecast leakage across users' clocks, and the web
client served from the same origin."""

from __future__ import annotations

import re
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from axiom.api.app import create_app
from axiom.api.config import Settings
from axiom.api.service import ACCOUNT, FoldmarkService, ServiceError
from axiom.execution import decisions


def sign_in(c: TestClient, email: str) -> dict[str, str]:
    r0 = c.post("/v1/auth/request-code", json={"email": email})
    assert r0.status_code == 200
    body = c.get("/v1/dev/mailbox", params={"email": email, "ticket": r0.json()["demo_ticket"]}).json()["message"]["body"]
    code = re.search(r"\b(\d{6})\b", body).group(1)
    tok = c.post("/v1/auth/verify", json={"email": email, "code": code}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def new_user(svc: FoldmarkService, email: str) -> str:
    ticket = svc.store.request_code(email)
    code = re.search(r"\b(\d{6})\b", svc.store.mailbox_latest(email, ticket)["body"]).group(1)
    _, user, _ = svc.store.verify_code(email, code)
    svc.start_sample(user)
    return user


def automatic_rule(svc: FoldmarkService, user: str) -> None:
    d = svc.ask(user, "Keep my US fund at 50% and rebalance above 55%")["facts"]
    svc.consent(user, d["draft_id"], "AUTOMATIC", True)


def kinds(svc: FoldmarkService, user: str, kind: str) -> list[dict]:
    return [e["payload"] for e in svc.engine.ledger.events(user, ACCOUNT) if e["kind"] == kind]


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "demo", worker=False)


def test_rules_job_crash_after_the_decision_resumes_without_a_second_decision(settings, monkeypatch):
    svc = FoldmarkService(settings)
    user = new_user(svc, "crash@example.com")
    automatic_rule(svc, user)
    real = decisions.approve_proposal

    def crash(*a, **k):  # the process dies after recording the decision, before the plan starts
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(decisions, "approve_proposal", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        svc.advance(user, 1)
    assert svc.store.clock_session(user) == 1
    assert len(kinds(svc, user, "DECISION_RECORDED")) == 1 and kinds(svc, user, "PLAN_CREATED") == []
    assert svc.jobs.get(f"rules:{user}:1")["status"] == "FAILED"
    monkeypatch.setattr(decisions, "approve_proposal", real)

    out = svc.worker_tick()  # catch-up: the job runs again (attempt 2) and finishes the plan
    assert out["caught_up"] == 1
    job = svc.jobs.get(f"rules:{user}:1")
    assert job["status"] == "DONE" and job["attempts"] == 2
    assert job["result"]["evaluations"][0]["resumed"] is True
    assert len(kinds(svc, user, "DECISION_RECORDED")) == 1  # never decided twice
    assert len(kinds(svc, user, "PLAN_CREATED")) == 1
    svc.worker_tick()
    assert len(kinds(svc, user, "PLAN_CREATED")) == 1 and len(kinds(svc, user, "ORDER_SUBMITTED")) == 1
    svc.advance(user, 3)
    assert svc.portfolio(user)["valuation"]["total_cad"] == "1999.70"  # same as the uninterrupted run
    svc.close()


def test_restart_mid_job_catches_up_and_reproduces_the_account(settings):
    svc = FoldmarkService(settings)
    user = new_user(svc, "restart@example.com")
    automatic_rule(svc, user)
    # crash window: the clock moved to session 1 but the process died before the rules job ran
    days = svc.engine.market.session_dates
    from axiom.execution.fixtures import decision_time

    svc.engine.advance(user, ACCOUNT, decision_time(days[1]))
    svc.store.set_clock(user, 1)
    svc.jobs.claim(f"rules:{user}:1", "rules", 1, svc.owner, lease_s=30, max_attempts=3)  # held, never finished
    svc.close()

    svc2 = FoldmarkService(settings)  # restart: replay + reconcile, chain verified
    assert svc2.integrity["ok"] is True and svc2.halted is None
    assert svc2.worker_tick()["caught_up"] == 0  # the dead runner's lease has not expired yet
    svc2.jobs.clock = lambda: time.time() + 60
    assert svc2.worker_tick()["caught_up"] == 1
    assert len(kinds(svc2, user, "DECISION_RECORDED")) == 1 and len(kinds(svc2, user, "PLAN_CREATED")) == 1
    svc2.advance(user, 3)
    pf = svc2.portfolio(user)
    svc2.close()

    svc3 = FoldmarkService(settings)
    pf3 = svc3.portfolio(user)
    assert pf3["valuation"] == pf["valuation"] and pf3["account_version"] == pf["account_version"]
    assert pf3["valuation"]["total_cad"] == "1999.70"
    svc3.close()


def test_autoplay_advances_on_its_timer_and_stops_at_the_fixture_end(settings):
    svc = FoldmarkService(settings)
    user = new_user(svc, "auto@example.com")
    with pytest.raises(ServiceError, match="seconds"):
        svc.set_autoplay(user, True, 1)
    a = svc.set_autoplay(user, True, 5)
    assert a["enabled"] is True and a["next_step_at"]
    t0 = time.time()
    svc.worker_tick(t0 + 1)
    assert svc.store.clock_session(user) == 0  # not due yet
    svc.worker_tick(t0 + 6)
    assert svc.store.clock_session(user) == 1
    svc.worker_tick(t0 + 7)
    assert svc.store.clock_session(user) == 1  # next step is 5 s after the last one
    assert svc.jobs.get(f"rules:{user}:1")["status"] == "DONE" and svc.jobs.get("forecast:1")["status"] == "DONE"
    svc.set_autoplay(user, False, 5)
    svc.worker_tick(t0 + 100)
    assert svc.store.clock_session(user) == 1 and svc.autoplay_status(user)["stopped_reason"] == "stopped by you"

    svc.advance(user, 10)
    svc.store.set_clock(user, 63)  # jump near the end (test only)
    svc.engine.advance(user, ACCOUNT, svc.clock(user).at)
    svc.set_autoplay(user, True, 5)
    svc.worker_tick(time.time() + 6)
    st = svc.autoplay_status(user)
    assert svc.store.clock_session(user) == 64
    assert st["enabled"] is False and st["stopped_reason"] == "reached the end of the synthetic market"
    with pytest.raises(ServiceError, match="no more sessions"):
        svc.set_autoplay(user, True, 5)
    svc.close()


def test_integrity_failure_halts_every_write_and_autoplay(settings):
    svc = FoldmarkService(settings)
    user = new_user(svc, "halt@example.com")
    svc.set_autoplay(user, True, 5)
    svc.close()
    raw = sqlite3.connect(settings.ledger_db)
    raw.execute("UPDATE events SET occurred_at = '2020-01-01T00:00:00+00:00' WHERE seq = 1")  # hashed field
    raw.commit()
    raw.close()

    svc = FoldmarkService(settings)  # the start-up check fails: start halted
    assert svc.halted and svc.integrity["ok"] is False
    assert svc.autoplay_status(user)["enabled"] is False
    for cmd in (lambda: svc.advance(user, 1), lambda: svc.pause(user), lambda: svc.set_autoplay(user, True, 5)):
        with pytest.raises(ServiceError) as e:
            cmd()
        assert e.value.code == "ENGINE_HALTED" and e.value.status == 503
    assert svc.worker_tick()["halted"]
    svc.close()


def test_forecasts_never_show_a_user_anything_after_their_own_clock(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "demo", worker=False))
    with TestClient(app) as c:
        ha, hb = sign_in(c, "a@example.com"), sign_in(c, "b@example.com")
        c.post("/v1/practice/sample", headers=ha)
        c.post("/v1/practice/sample", headers=hb)
        for _ in range(3):
            c.post("/v1/practice/advance", headers=ha, json={"sessions": 8})  # A -> 24
        for _ in range(5):
            c.post("/v1/practice/advance", headers=hb, json={"sessions": 9})  # B -> 45
        fa = c.get("/v1/forecasts", headers=ha).json()
        fb = c.get("/v1/forecasts", headers=hb).json()
        assert fa["session"] == 24 and fb["session"] == 45
        assert {r["as_of"] for r in fa["forecasts"]} == {fa["as_of"]}
        held = {r["instrument_id"] for r in fa["forecasts"] if r["held"]}
        assert held == {"syn:us-broad", "syn:ca-broad"}
        cal_a = {x["horizon_sessions"]: x for x in fa["calibration"]}
        cal_b = {x["horizon_sessions"]: x for x in fb["calibration"]}
        assert cal_a[1]["scored"] < cal_b[1]["scored"]
        assert all(o["realized_date"] <= "2026-02-09" for o in fa["recent_outcomes"])  # A's session 24

        future = next(r["forecast_id"] for r in fb["forecasts"])
        assert c.get(f"/v1/forecasts/{future}", headers=ha).status_code == 404  # B's present is A's future
        assert c.get(f"/v1/forecasts/{future}", headers=hb).json()["score_status"] == "PENDING"
        old = next(r["forecast_id"] for r in fa["forecasts"] if r["horizon_sessions"] == 5)  # matures at 29
        da, db = c.get(f"/v1/forecasts/{old}", headers=ha).json(), c.get(f"/v1/forecasts/{old}", headers=hb).json()
        assert da["score"] is None and da["score_status"] == "PENDING"
        assert db["score"]["status"] == "SCORED"
        assert c.get("/v1/forecasts", headers=ha, params={"horizon": 7}).json()["error"]["code"] == "INVALID_HORIZON"
        sc = c.get("/v1/scan", headers=ha).json()
        assert sc["forecast_ids"]["syn:us-broad"]["20"] in {r["forecast_id"] for r in fa["forecasts"]}
        st = c.get("/v1/system/status", headers=ha).json()
        assert st["you"]["session"] == 24 and st["you"]["rules_job"] == "DONE" and st["live_trading"] is False
    app.state.service.close()


def test_the_worker_thread_runs_inside_the_server(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "demo", worker_tick_seconds=0.05))
    with TestClient(app) as c:
        h = sign_in(c, "w@example.com")
        c.post("/v1/practice/sample", headers=h)
        r = c.post("/v1/practice/autoplay", headers=h, json={"enabled": True, "interval_seconds": 5})
        assert r.json()["enabled"] is True
        assert c.post("/v1/practice/autoplay", headers=h, json={"enabled": True, "interval_seconds": 2}).status_code == 422
        deadline = time.time() + 5
        while c.get("/v1/health").json()["engine"]["worker"]["ticks"] < 3 and time.time() < deadline:
            time.sleep(0.05)
        health = c.get("/v1/health").json()
        assert health["engine"]["worker"]["running"] is True and health["engine"]["integrity"]["ok"] is True
        assert "@" not in str(health)  # public health carries no user data
        assert c.post("/v1/practice/autoplay", headers=h, json={"enabled": False}).json()["enabled"] is False
    assert app.state.service.worker_info["running"] is False  # stopped with the server
    app.state.service.close()


def test_web_client_is_served_from_the_same_origin(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>Foldmark</title>")
    app = create_app(Settings(data_dir=tmp_path / "demo", worker=False, web_dir=web))
    with TestClient(app) as c:
        assert "Foldmark" in c.get("/").text
        assert c.get("/v1/health").json()["web_client"] is True
        assert c.get("/v1/portfolio").status_code == 401  # API routes still win over the static mount
    app.state.service.close()


def test_an_unexpected_error_stops_autoplay_instead_of_retrying_every_tick(settings, monkeypatch):
    svc = FoldmarkService(settings)
    user = new_user(svc, "err@example.com")
    svc.set_autoplay(user, True, 5)

    def broken(*a, **k):
        raise RuntimeError("disk error")

    monkeypatch.setattr(svc.engine, "advance", broken)
    out = svc.worker_tick(time.time() + 6)
    assert out["errors"] == ["autoplay: RuntimeError"]
    a = svc.autoplay_status(user)
    assert a["enabled"] is False and "RuntimeError" in a["stopped_reason"]
    assert svc.store.clock_session(user) == 0  # the failed step did not move the clock
    svc.close()


def test_a_pending_forecast_job_blocks_the_step_before_the_clock_moves(settings):
    svc = FoldmarkService(settings)
    user = new_user(svc, "lease@example.com")
    svc.jobs.claim("forecast:1", "forecast", 1, "dead-runner", lease_s=30, max_attempts=3)
    with pytest.raises(ServiceError) as e:
        svc.advance(user, 1)
    assert e.value.code == "JOB_PENDING" and svc.store.clock_session(user) == 0
    svc.jobs.clock = lambda: time.time() + 60  # the dead runner's lease expires
    svc.advance(user, 1)
    assert svc.store.clock_session(user) == 1 and svc.jobs.get("forecast:1")["attempts"] == 2
    svc.close()
