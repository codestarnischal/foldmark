"""Regression tests for the independent E1 audit (docs/GATES.md, "Independent review").

Each test reproduces one finding against the SYNTHETIC fixture and asserts the corrected
behaviour. Finding ids (C = critical, M = major, m = minor) match the review record.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import timedelta
from decimal import Decimal

import pytest
import yaml

from axiom.execution import policy as pol
from axiom.execution.acceptance import FIXTURE_DIR, build_engine
from axiom.execution.decisions import run_drift_rule
from axiom.execution.engine import CostConfig, EngineError, PracticeEngine
from axiom.execution.fixtures import at_et, close_time, decision_time
from axiom.execution.ledger import (
    ConcurrencyError,
    IdempotencyConflict,
    Ledger,
    ReconciliationError,
)
from axiom.execution.money import Currency, FxRate, fx_leg

D = Decimal
T, A = "tenant-a", "acct"
MODEL = "fixture-momentum-v1"
ALL = ["syn:alpha", "syn:beta", "syn:gamma", "syn:thin", "syn:ca-broad", "syn:us-broad"]


def at_dec(eng: PracticeEngine, s: int):
    return decision_time(eng.market.session_dates[s])


def after_close(eng: PracticeEngine, s: int):
    return close_time(eng.market.session_dates[s]) + timedelta(minutes=30)


def expiry(eng: PracticeEngine, s: int):
    return close_time(eng.market.session_dates[s]) + timedelta(minutes=1)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "ledger.sqlite"


@pytest.fixture
def eng(path):
    e = build_engine(path)
    yield e
    e.ledger.close()


def practice(eng, cash="1000", account=A, seed=None, max_order="5000", scope=None):
    t0 = at_dec(eng, 0)
    eng.open_account(T, account, "PRACTICE", t0)
    if seed is not None:
        eng.seed_sample(T, account, seed, {}, t0)
    if cash:
        eng.deposit(T, account, "CAD", D(cash), t0, f"dep:{account}")
    eng.consent_rule(
        T,
        account,
        "r",
        1,
        {
            "kind": "test",
            "model_id": MODEL,
            "scope": scope or ALL,
            "max_order_value": max_order,
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=200),
        at=t0,
    )


def intent(eng, iid, side, qty, s, *, exp_s=None, account=A, notional=None, pin=True):
    bar, _ = eng.quote(iid, at_dec(eng, s))
    return pol.OrderIntent(
        instrument_id=iid,
        side=side,
        currency=eng.market.instruments[iid].currency.value,
        quantity=D(qty) if qty is not None else None,
        notional=notional,
        est_price=eng.est_fill_price(iid, side, bar.close),
        rule_id="r",
        rule_version=1,
        model_id=MODEL,
        data_evidence="SYNTHETIC",
        account_version=eng.state(T, account).version if pin else None,
        expires_at=expiry(eng, exp_s if exp_s is not None else s + 1),
    )


def plan_for(sell_iid, buy_iid, from_ccy, to_ccy, pid="p1"):
    return {
        "plan_id": pid,
        "decision_id": "d1",
        "rule_id": "r",
        "rule_version": 1,
        "model_id": MODEL,
        "sell_instrument": sell_iid,
        "buy_instrument": buy_iid,
        "from_currency": from_ccy,
        "to_currency": to_ccy,
    }


def kinds(eng, account=A):
    return [e["kind"] for e in eng.ledger.events(T, account)]


def reload(path) -> PracticeEngine:
    return build_engine(path)


# -- critical -----------------------------------------------------------------------------------


def test_c1_reading_a_missing_cash_bucket_does_not_change_state(eng, path):
    """C1: a blocked USD buy read st.bucket('USD') via setdefault, adding a phantom bucket to the
    cached state; the next snapshot hash then disagreed with replay and restart failed closed."""
    practice(eng)
    oid, res = eng.submit(T, A, intent(eng, "syn:us-broad", "BUY", "1", 3), at_dec(eng, 3), "u")
    assert oid is None and "INSUFFICIENT_SETTLED_CASH" in res.codes()
    assert sorted(eng.state(T, A).cash) == ["CAD"]
    eng.deposit(T, A, "CAD", D("1"), at_dec(eng, 3), "after")
    eng.ledger.close()
    assert reload(path).state(T, A).state_hash() == eng.state(T, A).state_hash()


def test_c2_cad_to_usd_conversion_divides_and_cannot_create_money(eng):
    """C2: CAD proceeds were multiplied by USDCAD (CAD per USD), turning CAD 1000 into ~USD 1250."""
    practice(eng, cash=None, seed={"syn:ca-broad": D("40")})
    t1 = at_dec(eng, 1)
    before = D(eng.valuation(eng.state(T, A), t1)["total_cad"])
    sell = dataclasses.replace(
        intent(eng, "syn:ca-broad", "SELL", "40", 1, pin=False), plan_id="p1", decision_id="d1"
    )
    oid, res = eng.create_plan(
        T, A, plan_for("syn:ca-broad", "syn:us-broad", "CAD", "USD"), sell, t1
    )
    assert oid and res.approved
    eng.advance(T, A, after_close(eng, 4))
    fx = next(e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FX_CONVERTED")
    assert (fx["rate_quote"], fx["fee_currency"]) == ("CAD_PER_USD", "CAD")
    expected = fx_leg("CAD", "USD", D(fx["from_amount"]), D(fx["rate"]), D(fx["fee"]))
    assert D(fx["to_amount"]) == expected < D(fx["from_amount"])
    st = eng.state(T, A)
    after = D(eng.valuation(st, after_close(eng, 4))["total_cad"])
    # ETF costs are zero and the fixture's broad ETFs and FX are flat here: the only loss is the
    # CAD FX fee, plus at most one cent of conversion rounding.
    assert eng.state(T, A).plans["p1"]["status"] == "COMPLETED"
    assert before - D(fx["fee"]) - D("0.02") <= after <= before - D(fx["fee"])


def test_c3_second_sell_of_the_same_holding_is_rejected_once_and_advance_terminates(eng, path):
    """C3: want == 0 committed ORDER_REJECTED then fell through to NO_FILL with the same key; the
    replay reset the cache and advance() looped forever."""
    practice(eng, cash=None, seed={"syn:gamma": D("10")})
    o1, _ = eng.submit(T, A, intent(eng, "syn:gamma", "SELL", "10", 5), at_dec(eng, 5), "s1")
    o2, _ = eng.submit(T, A, intent(eng, "syn:gamma", "SELL", "10", 5), at_dec(eng, 5), "s2")
    eng.advance(T, A, after_close(eng, 6))
    st = eng.state(T, A)
    assert st.orders[o1].status == "FILLED" and st.orders[o2].status == "REJECTED"
    assert kinds(eng).count("ORDER_REJECTED") == 1 and "NO_FILL" not in kinds(eng)
    eng.ledger.close()
    assert reload(path).state(T, A).state_hash() == st.state_hash()


def test_c3_replayed_command_returns_the_stored_state_not_the_callers(eng):
    practice(eng)
    st0 = eng.state(T, A)
    eng.deposit(T, A, "CAD", D("5"), at_dec(eng, 1), "k")
    stale = st0  # a caller holding an older copy retries the same command
    new, _, replayed = eng.ledger.append(
        stale,
        [("DEPOSIT", {"currency": "CAD", "amount": "5.00"})],
        occurred_at=at_dec(eng, 1),
        idempotency_key="k",
    )
    assert replayed and new.bucket("CAD").available == D("1005.00")


# -- major --------------------------------------------------------------------------------------


def test_m1_pause_during_a_partial_fill_cancels_the_remainder(eng, path):
    """M1: the execution-stage veto emitted ORDER_REJECTED for a PARTIAL order (illegal
    transition), wedging every later advance."""
    practice(eng)
    oid, _ = eng.submit(
        T, A, intent(eng, "syn:thin", "BUY", "25", 5, exp_s=9), at_dec(eng, 5), "thin"
    )
    eng.advance(T, A, after_close(eng, 6))
    assert eng.state(T, A).orders[oid].status == "PARTIAL"
    filled = D(eng.state(T, A).orders[oid].filled_qty)
    eng.pause(T, A, after_close(eng, 6))
    eng.advance(T, A, after_close(eng, 9))
    st = eng.state(T, A)
    o = st.orders[oid]
    assert o.status == "CANCELED" and D(o.filled_qty) == filled > 0
    assert st.bucket("CAD").reserved == 0  # reserve released
    cancel = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "ORDER_STATUS"][-1]
    assert cancel["status"] == "CANCELED" and cancel["reasons"][0][0] == "PAUSED"
    eng.ledger.close()
    assert reload(path).state(T, A).state_hash() == st.state_hash()


def test_m2_a_command_first_processes_events_already_due(eng):
    """M2: a pause committed after a due settlement made advance() try to back-date it forever."""
    practice(eng, cash=None, seed={"syn:gamma": D("10")})
    eng.submit(T, A, intent(eng, "syn:gamma", "SELL", "10", 1), at_dec(eng, 1), "sell")
    eng.advance(T, A, after_close(eng, 2))
    assert eng.state(T, A).bucket("CAD").unsettled > 0
    eng.pause(T, A, at_et(eng.market.session_dates[3], 12, 0))  # settlement was due at 09:30
    ks = kinds(eng)
    assert ks.index("SETTLEMENT") < ks.index("ACCOUNT_PAUSED")
    eng.advance(T, A, after_close(eng, 10))  # no back-dating error
    b = eng.state(T, A).bucket("CAD")
    assert b.unsettled == 0 and b.available > 0


def test_m3_cancel_after_a_fill_event_keeps_the_fill(eng):
    """M3: CANCEL_PENDING was scheduled at the order's submission time, so a cancel requested
    after a fill event erased that fill with hindsight."""
    practice(eng)
    oid, _ = eng.submit(T, A, intent(eng, "syn:alpha", "BUY", "5", 40), at_dec(eng, 40), "b")
    eng.cancel(T, A, oid, at_dec(eng, 41), "c")  # after the s41 close (the fill event)
    eng.advance(T, A, after_close(eng, 42))
    o = eng.state(T, A).orders[oid]
    assert o.status == "FILLED" and D(o.filled_qty) == 5


def test_m3_cancel_before_the_fill_event_prevents_the_fill(eng):
    practice(eng)
    oid, _ = eng.submit(T, A, intent(eng, "syn:alpha", "BUY", "5", 40), at_dec(eng, 40), "b")
    eng.cancel(T, A, oid, at_et(eng.market.session_dates[41], 12, 0), "c")  # before the close
    eng.advance(T, A, after_close(eng, 42))
    st = eng.state(T, A)
    assert st.orders[oid].status == "CANCELED" and "FILL" not in kinds(eng)
    assert st.bucket("CAD").available == D("1000.00") and st.bucket("CAD").reserved == 0


def test_m4_a_second_writer_with_a_stale_view_is_refused(eng, path):
    """M4: two engines on one file both committed against their own cached state; the file then
    failed to replay."""
    practice(eng, cash="300")
    other = PracticeEngine(Ledger(path), eng.market)
    other.state(T, A)
    eng.submit(T, A, intent(eng, "syn:alpha", "BUY", "20", 40), at_dec(eng, 40), "p1")
    with pytest.raises(ConcurrencyError):
        other.submit(T, A, intent(other, "syn:gamma", "BUY", "15", 40), at_dec(other, 40), "p2")
    # the refused writer drops its cache and sees the committed state on the next read
    assert other.state(T, A).state_hash() == eng.state(T, A).state_hash()
    other.ledger.close()
    eng.ledger.close()
    reload(path).state(T, A)


def test_m5_an_account_id_cannot_be_reopened_in_another_mode(eng):
    eng.open_account(T, "x", "DEMO", at_dec(eng, 0))
    with pytest.raises(EngineError, match="already exists in DEMO"):
        eng.open_account(T, "x", "PRACTICE", at_dec(eng, 1))


# -- minor --------------------------------------------------------------------------------------


def test_m1_minor_open_account_retry_returns_the_live_state(eng):
    """m1: an idempotent open_account retry replaced the cached state with a blank account."""
    practice(eng)
    st = eng.open_account(T, A, "PRACTICE", at_dec(eng, 1))
    assert st.bucket("CAD").available == D("1000.00") and st.version > 1
    eng.deposit(T, A, "CAD", D("1"), at_dec(eng, 1), "after-retry")


def test_m2_minor_an_idempotency_key_cannot_cross_accounts(eng):
    """m2: account A2 reusing A1's key got A1's order id back as its own success."""
    practice(eng, account="A1")
    practice(eng, account="A2")
    eng.submit(
        T, "A1", intent(eng, "syn:alpha", "BUY", "1", 40, account="A1"), at_dec(eng, 40), "k"
    )
    with pytest.raises(IdempotencyConflict):
        eng.submit(
            T, "A2", intent(eng, "syn:gamma", "BUY", "3", 40, account="A2"), at_dec(eng, 40), "k"
        )
    eng.deposit(T, "A1", "CAD", D("50"), at_dec(eng, 41), "topup")
    with pytest.raises(IdempotencyConflict):
        eng.deposit(T, "A2", "CAD", D("50"), at_dec(eng, 41), "topup")
    with pytest.raises(IdempotencyConflict):  # same account, different request
        eng.deposit(T, "A1", "CAD", D("60"), at_dec(eng, 41), "topup")


def test_m3_minor_fills_never_exceed_the_consented_order_limit(eng):
    """m3: the execution recheck passed zeros, so a fill above max_order_value was accepted."""
    practice(eng, max_order="238.00")
    _oid, res = eng.submit(T, A, intent(eng, "syn:alpha", "BUY", "19", 40), at_dec(eng, 40), "b")
    assert res.approved
    eng.advance(T, A, after_close(eng, 41))
    fills = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL"]
    assert fills and sum(D(f["value"]) for f in fills) <= D("238.00")


def test_m4_minor_plan_fx_converts_proceeds_net_of_commission(path):
    """m4: the FX step converted gross proceeds although only value - commission was credited."""
    base = build_engine(path)
    eng = PracticeEngine(base.ledger, base.market, costs=CostConfig(commission=D("1.00")))
    ob = yaml.safe_load((FIXTURE_DIR / "expected.yaml").read_text())["onboarding"]
    t0 = at_dec(eng, 0)
    eng.open_account(T, A, "PRACTICE", t0)
    eng.seed_sample(T, A, {k: D(v) for k, v in ob["seed_positions"].items()}, {}, t0)
    rid = ob["rule"]["rule_id"]
    eng.consent_rule(
        T,
        A,
        rid,
        1,
        {
            "kind": "drift-rebalance",
            "model_id": "rule:drift-rebalance-v1",
            "scope": ["syn:us-broad", "syn:ca-broad"],
            "target_weight": "0.50",
            "upper_band": "0.55",
            "overweight_instrument": "syn:us-broad",
            "underweight_instrument": "syn:ca-broad",
            "max_order_value": "500",
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=90),
        at=t0,
    )
    dec = run_drift_rule(eng, T, A, rid, at_dec(eng, 1))
    eng.advance(T, A, after_close(eng, 5))
    st = eng.state(T, A)
    fill = next(e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL")
    fx = next(e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FX_CONVERTED")
    assert D(fx["from_amount"]) == D(fill["value"]) - D("1.00")
    assert st.plans[dec["plan_id"]]["status"] == "COMPLETED"
    base.ledger.close()


def test_m5_minor_plan_with_no_buy_quote_fails_instead_of_waiting_forever(eng):
    practice(eng, cash=None, seed={"syn:us-broad": D("10")}, scope=["syn:us-broad", "syn:delta"])
    sell = dataclasses.replace(
        intent(eng, "syn:us-broad", "SELL", "10", 1, pin=False), plan_id="p1", decision_id="d1"
    )
    eng.create_plan(T, A, plan_for("syn:us-broad", "syn:delta", "USD", "CAD"), sell, at_dec(eng, 1))
    eng.advance(T, A, after_close(eng, 6))
    st = eng.state(T, A)
    assert st.plans["p1"]["status"] == "FAILED"
    note = next(
        e["payload"]
        for e in eng.ledger.events(T, A)
        if e["kind"] == "PLAN_STEP_DONE" and e["payload"].get("plan_status") == "FAILED"
    )
    assert note["reason"].startswith("DATA_UNAVAILABLE")
    assert st.bucket("CAD").available > 0  # converted proceeds stay as cash


def test_m6_minor_create_plan_retry_after_a_veto_writes_one_failure(eng):
    practice(eng, cash=None, seed={"syn:us-broad": D("10")})
    eng.pause(T, A, at_dec(eng, 1))
    sell = dataclasses.replace(
        intent(eng, "syn:us-broad", "SELL", "10", 1, pin=False), plan_id="p1", decision_id="d1"
    )
    plan = plan_for("syn:us-broad", "syn:ca-broad", "USD", "CAD")
    for _ in range(2):
        oid, res = eng.create_plan(T, A, plan, sell, at_dec(eng, 1))
        assert oid is None and "PAUSED" in res.codes()
    assert kinds(eng).count("PLAN_STEP_DONE") == 1 and kinds(eng).count("POLICY_BLOCKED") == 1
    assert eng.state(T, A).plans["p1"]["status"] == "FAILED"


# -- notes ----------------------------------------------------------------------------------------


def test_note_idempotency_key_and_command_grouping_are_inside_the_hash_chain(eng, path):
    practice(eng)
    eng.deposit(T, A, "CAD", D("500"), at_dec(eng, 1), "dep-500")
    eng.ledger.close()
    con = sqlite3.connect(path)
    con.execute("UPDATE events SET idempotency_key='forged' WHERE idempotency_key='dep-500'")
    con.commit()
    con.close()
    with pytest.raises(ReconciliationError):
        reload(path).state(T, A)


def test_note_order_and_decision_ids_are_deterministic(tmp_path):
    hashes = []
    for i in range(2):
        e = build_engine(tmp_path / f"l{i}.sqlite")
        practice(e)
        oid, _ = e.submit(T, A, intent(e, "syn:alpha", "BUY", "5", 40), at_dec(e, 40), "b")
        e.advance(T, A, after_close(e, 42))
        hashes.append((oid, e.state(T, A).state_hash()))
        e.ledger.close()
    assert hashes[0] == hashes[1]


def test_note_fx_age_is_counted_in_toronto_sessions(eng):
    """An FX observation late on a Toronto evening is already the next day in UTC. Ageing it by
    its UTC date would under-count staleness by one session."""
    d0, d1 = eng.market.session_dates[10], eng.market.session_dates[11]
    late = at_et(d0, 23, 30)  # 04:30 UTC on the next calendar day
    assert late.date() != d0
    eng.market.fx = [
        FxRate(
            Currency.USD,
            Currency.CAD,
            D("1.2500"),
            late.isoformat(),
            (late + timedelta(minutes=15)).isoformat(),
            "test",
        )
    ]
    _, age = eng.fx_rate(at_dec(eng, 11))
    assert age == 1  # one completed Toronto session (d1) since the observation's session d0
    assert eng.market.sessions_old(late.date(), decision_time(d1)) == 0  # the UTC-date answer
