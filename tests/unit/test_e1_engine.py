"""E1 edge cases on the SYNTHETIC fixture: leakage, timing, partial fills, cancels, stale data,
idempotency, policy vetoes at proposal and execution, pause, restart, tamper and isolation."""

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
from axiom.execution.engine import EngineError, PracticeEngine
from axiom.execution.fixtures import close_time, decision_time
from axiom.execution.ledger import LedgerError, ReconciliationError
from axiom.execution.state import InvariantError
from axiom.paths import repo_root

D = Decimal
T, A = "tenant-a", "acct"
MODEL = "fixture-momentum-v1"


def after_close(eng: PracticeEngine, s: int):
    return close_time(eng.market.session_dates[s]) + timedelta(minutes=30)


def at_decision(eng: PracticeEngine, s: int):
    return decision_time(eng.market.session_dates[s])


def expiry(eng: PracticeEngine, s: int):
    return close_time(eng.market.session_dates[s]) + timedelta(minutes=1)


@pytest.fixture
def eng(tmp_path):
    e = build_engine(tmp_path / "ledger.sqlite")
    yield e
    e.ledger.close()


def practice(
    eng: PracticeEngine, cash: str = "1000", scope=None, tenant: str = T, account: str = A
):
    t0 = at_decision(eng, 0)
    eng.open_account(tenant, account, "PRACTICE", t0)
    eng.deposit(tenant, account, "CAD", D(cash), t0, f"dep:{account}")
    scope = scope or ["syn:alpha", "syn:beta", "syn:gamma", "syn:thin", "syn:ca-broad"]
    eng.consent_rule(
        tenant,
        account,
        "r",
        1,
        {
            "kind": "test",
            "model_id": MODEL,
            "scope": scope,
            "max_order_value": "5000",
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=200),
        at=t0,
    )


def buy(
    eng: PracticeEngine,
    iid: str,
    qty: str,
    s: int,
    *,
    exp_s: int | None = None,
    rule_version: int = 1,
    version_offset: int = 0,
    tenant: str = T,
    account: str = A,
) -> pol.OrderIntent:
    at = at_decision(eng, s)
    bar, _ = eng.quote(iid, at)
    assert bar is not None
    st = eng.state(tenant, account)
    return pol.OrderIntent(
        instrument_id=iid,
        side="BUY",
        currency=eng.market.instruments[iid].currency.value,
        quantity=D(qty),
        notional=None,
        est_price=eng.est_fill_price(iid, "BUY", bar.close),
        rule_id="r",
        rule_version=rule_version,
        model_id=MODEL,
        data_evidence="SYNTHETIC",
        account_version=st.version + version_offset,
        expires_at=expiry(eng, exp_s if exp_s is not None else s + 1),
    )


def kinds(eng: PracticeEngine, tenant: str = T, account: str = A) -> list[str]:
    return [e["kind"] for e in eng.ledger.events(tenant, account)]


# -- causality and timing -----------------------------------------------------------------------


def test_point_in_time_history_never_leaks(eng):
    for s, d in enumerate(eng.market.session_dates):
        at = decision_time(d)
        for iid in eng.market.instruments:
            h = eng.market.history(iid, at)
            assert all(b.available_at <= at for b in h)
            assert all(b.session <= s for b in h)
        # 10 minutes after the close the bar is not yet available (published 15 minutes after)
        early = close_time(d) + timedelta(minutes=10)
        b = eng.market.latest_bar("syn:alpha", early)
        assert b is None or b.session < s


def test_fill_uses_next_session_never_the_decision_close(eng):
    practice(eng)
    _, res = eng.submit(T, A, buy(eng, "syn:alpha", "5", 40), at_decision(eng, 40), "k1")
    assert res.approved
    eng.advance(T, A, after_close(eng, 41))
    fill = next(e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL")
    assert fill["event_session"] == 41
    assert fill["reference_close"] == "12.51"  # s41 close, not the s40 close of 12.50


# -- partial fills, cancel, expiry ----------------------------------------------------------------


def test_partial_fills_respect_participation_cap(eng):
    practice(eng)
    oid, res = eng.submit(T, A, buy(eng, "syn:thin", "25", 5, exp_s=9), at_decision(eng, 5), "thin")
    assert res.approved and oid
    eng.advance(T, A, after_close(eng, 9))
    fills = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL"]
    # volume 100 x 10% participation = 10 per session
    assert [(f["event_session"], f["quantity"], f["status_after"]) for f in fills] == [
        (6, "10", "PARTIAL"),
        (7, "10", "PARTIAL"),
        (8, "5", "FILLED"),
    ]
    st = eng.state(T, A)
    assert st.positions["syn:thin"] == "25"
    b = st.bucket("CAD")  # est/fill price ceil_tick(8.00 x 1.0014) = 8.02; 25 x 8.02 = 200.50
    assert (b.available, b.reserved) == (D("799.50"), D("0.00"))


def test_cancel_remaining_quantity_keeps_fills(eng):
    practice(eng)
    oid, _ = eng.submit(T, A, buy(eng, "syn:thin", "25", 5, exp_s=9), at_decision(eng, 5), "thin")
    eng.advance(T, A, after_close(eng, 6))
    assert eng.state(T, A).orders[oid].status == "PARTIAL"
    eng.cancel(T, A, oid, after_close(eng, 6), "cancel-1")
    eng.advance(T, A, after_close(eng, 9))
    st = eng.state(T, A)
    o = st.orders[oid]
    assert (o.status, o.filled_qty) == ("CANCELED", "10")
    assert st.positions["syn:thin"] == "10"
    b = st.bucket("CAD")
    assert (b.available, b.reserved) == (
        D("919.80"),
        D("0.00"),
    )  # 1000 - 10 x 8.02; reserve released


def test_zero_capacity_event_is_recorded_and_next_event_fills(eng):
    practice(eng)
    bars = eng.market.bars["syn:thin"]
    eng.market.bars["syn:thin"] = [
        dataclasses.replace(b, volume=0) if b.session == 6 else b for b in bars
    ]
    oid, _ = eng.submit(T, A, buy(eng, "syn:thin", "5", 5, exp_s=9), at_decision(eng, 5), "thin0")
    eng.advance(T, A, after_close(eng, 9))  # must terminate
    evs = eng.ledger.events(T, A)
    assert [e["payload"]["event_session"] for e in evs if e["kind"] == "NO_FILL"] == [6]
    assert [e["payload"]["event_session"] for e in evs if e["kind"] == "FILL"] == [7]
    assert eng.state(T, A).orders[oid].status == "FILLED"


def test_stale_next_event_expires_order_and_releases_reserve(eng):
    practice(eng)
    oid, res = eng.submit(T, A, buy(eng, "syn:beta", "5", 37), at_decision(eng, 37), "beta")
    assert res.approved  # s37 bar is fresh at the s37 decision; beta publishes nothing after s37
    eng.advance(T, A, after_close(eng, 39))
    st = eng.state(T, A)
    o = st.orders[oid]
    assert o.status == "EXPIRED"
    exp = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "ORDER_STATUS"]
    assert exp[-1]["status"] == "EXPIRED" and exp[-1]["reason"].startswith("STALE_QUOTE")
    assert (st.bucket("CAD").available, st.bucket("CAD").reserved) == (D("1000.00"), D("0.00"))
    assert "syn:beta" not in st.positions


def test_stale_quote_is_vetoed_at_proposal(eng):
    practice(eng)
    intent = dataclasses.replace(buy(eng, "syn:beta", "1", 37), expires_at=expiry(eng, 41))
    oid, res = eng.submit(T, A, intent, at_decision(eng, 40), "beta-stale")
    assert oid is None and "STALE_QUOTE" in res.codes()
    assert kinds(eng)[-1] == "POLICY_BLOCKED"


# -- idempotency, versions, cash ------------------------------------------------------------------


def test_idempotent_retry_has_no_duplicate_effect(eng):
    practice(eng)
    intent = buy(eng, "syn:alpha", "5", 40)
    o1, _ = eng.submit(T, A, intent, at_decision(eng, 40), "same-key")
    n = len(eng.ledger.events(T, A))
    o2, r2 = eng.submit(T, A, intent, at_decision(eng, 40), "same-key")
    assert o1 == o2 and r2.approved
    assert len(eng.ledger.events(T, A)) == n
    assert len(eng.state(T, A).orders) == 1
    eng.advance(T, A, after_close(eng, 41))
    m = len(eng.ledger.events(T, A))
    eng.advance(T, A, after_close(eng, 41))
    assert len(eng.ledger.events(T, A)) == m


def test_stale_account_version_is_vetoed(eng):
    practice(eng)
    oid, res = eng.submit(
        T, A, buy(eng, "syn:alpha", "5", 40, version_offset=-1), at_decision(eng, 40), "v"
    )
    assert oid is None and res.codes() == ["ACCOUNT_VERSION_CHANGED"]


def test_expired_proposal_is_vetoed(eng):
    practice(eng)
    intent = dataclasses.replace(
        buy(eng, "syn:alpha", "5", 40), expires_at=at_decision(eng, 40) - timedelta(minutes=1)
    )
    oid, res = eng.submit(T, A, intent, at_decision(eng, 40), "exp")
    assert oid is None and "PROPOSAL_EXPIRED" in res.codes()


def test_unsettled_proceeds_are_not_spendable(eng):
    t0 = at_decision(eng, 0)
    eng.open_account(T, A, "PRACTICE", t0)
    eng.seed_sample(T, A, {"syn:gamma": D("10")}, {}, t0)
    eng.consent_rule(
        T,
        A,
        "r",
        1,
        {
            "kind": "test",
            "model_id": MODEL,
            "scope": ["syn:gamma", "syn:alpha"],
            "max_order_value": "5000",
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=200),
        at=t0,
    )
    st = eng.state(T, A)
    sell = pol.OrderIntent(
        "syn:gamma",
        "SELL",
        "CAD",
        D("10"),
        None,
        D("15.00"),
        "r",
        1,
        MODEL,
        "SYNTHETIC",
        st.version,
        expiry(eng, 2),
    )
    eng.submit(T, A, sell, at_decision(eng, 1), "sell")
    eng.advance(T, A, at_decision(eng, 2))
    b = eng.state(T, A).bucket("CAD")
    assert (b.available, b.unsettled) == (D("0.00"), D("149.70"))  # floor_tick(15 x 0.9986) = 14.97
    oid, res = eng.submit(T, A, buy(eng, "syn:alpha", "5", 2), at_decision(eng, 2), "buy-early")
    assert oid is None and res.codes() == ["INSUFFICIENT_SETTLED_CASH"]
    eng.advance(T, A, at_decision(eng, 3))  # T+1 settlement at the s3 open
    assert eng.state(T, A).bucket("CAD").available == D("149.70")
    oid, res = eng.submit(T, A, buy(eng, "syn:alpha", "5", 3), at_decision(eng, 3), "buy-settled")
    assert oid is not None and res.approved


# -- consent and pause at the execution boundary --------------------------------------------------


def test_consent_change_rejects_open_order_at_execution(eng):
    practice(eng)
    oid, _ = eng.submit(T, A, buy(eng, "syn:alpha", "5", 40), at_decision(eng, 40), "c1")
    eng.consent_rule(
        T,
        A,
        "r",
        2,
        {
            "kind": "test",
            "model_id": MODEL,
            "scope": ["syn:alpha"],
            "max_order_value": "100",
            "max_position_weight": "1.0",
        },
        expires_at=at_decision(eng, 60),
        at=at_decision(eng, 40) + timedelta(minutes=5),
    )
    eng.advance(T, A, after_close(eng, 41))
    st = eng.state(T, A)
    assert st.orders[oid].status == "REJECTED"
    rej = next(e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "ORDER_REJECTED")
    assert rej["stage"] == "execution" and rej["reasons"][0][0] == "CONSENT_REQUIRED"
    assert (st.bucket("CAD").available, st.bucket("CAD").reserved) == (D("1000.00"), D("0.00"))


def test_revoked_rule_rejects_open_order(eng):
    practice(eng)
    oid, _ = eng.submit(T, A, buy(eng, "syn:alpha", "5", 40), at_decision(eng, 40), "c2")
    eng.revoke_rule(T, A, "r", at_decision(eng, 40) + timedelta(minutes=5))
    eng.advance(T, A, after_close(eng, 41))
    assert eng.state(T, A).orders[oid].status == "REJECTED"


def test_pause_blocks_submission_and_rejects_open_order(eng):
    practice(eng)
    oid, _ = eng.submit(T, A, buy(eng, "syn:alpha", "5", 40), at_decision(eng, 40), "p1")
    eng.pause(T, A, at_decision(eng, 40) + timedelta(minutes=5))
    o2, res = eng.submit(
        T, A, buy(eng, "syn:gamma", "1", 40), at_decision(eng, 40) + timedelta(minutes=6), "p2"
    )
    assert o2 is None and "PAUSED" in res.codes()
    eng.advance(T, A, after_close(eng, 41))
    st = eng.state(T, A)
    assert st.orders[oid].status == "REJECTED"
    assert "syn:alpha" not in st.positions


def _onboarding(eng: PracticeEngine):
    ob = yaml.safe_load((repo_root() / FIXTURE_DIR / "expected.yaml").read_text())["onboarding"]
    t0 = at_decision(eng, ob["seed_session"])
    eng.open_account(T, A, "PRACTICE", t0)
    eng.seed_sample(T, A, {k: D(v) for k, v in ob["seed_positions"].items()}, {}, t0)
    r = ob["rule"]
    eng.consent_rule(
        T,
        A,
        r["rule_id"],
        r["version"],
        {
            "kind": "drift-rebalance",
            "model_id": "rule:drift-rebalance-v1",
            "scope": ["syn:us-broad", "syn:ca-broad"],
            "target_weight": r["target_weight"],
            "upper_band": r["upper_band"],
            "overweight_instrument": "syn:us-broad",
            "underweight_instrument": "syn:ca-broad",
            "max_order_value": "500",
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=90),
        at=t0,
    )
    return run_drift_rule(eng, T, A, r["rule_id"], at_decision(eng, ob["decision_session"]))


def test_pause_mid_plan_waits_then_completes_after_resume(eng):
    dec = _onboarding(eng)
    pid = dec["plan_id"]
    eng.advance(T, A, after_close(eng, 2))  # sell filled at s2, proceeds unsettled
    eng.pause(T, A, after_close(eng, 2))
    eng.advance(T, A, after_close(eng, 4))  # settled at the s3 open, but paused: no FX, no buy
    st = eng.state(T, A)
    assert eng.plan_status(st, pid) == "PAUSED_WAITING"
    assert "FX_CONVERTED" not in kinds(eng) and st.bucket("USD").available == D("112.00")
    eng.resume(T, A, at_decision(eng, 4))  # FX + buy submission at the resume time
    eng.advance(T, A, after_close(eng, 5))
    st = eng.state(T, A)
    assert eng.plan_status(st, pid) == "COMPLETED"
    buy_fill = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL"][-1]
    assert buy_fill["event_session"] == 5
    assert (
        eng.valuation(st, after_close(eng, 5))["total_cad"] == "1999.70"
    )  # flat prices: same outcome


def test_restart_mid_plan_matches_uninterrupted_run(tmp_path):
    a = build_engine(tmp_path / "a.sqlite")
    _onboarding(a)
    a.advance(T, A, after_close(a, 3))
    b = build_engine(tmp_path / "b.sqlite")
    _onboarding(b)
    b.advance(T, A, after_close(b, 2))
    b.ledger.close()
    b = build_engine(tmp_path / "b.sqlite")  # new process view: replay + reconcile from disk
    b.advance(T, A, after_close(b, 3))
    sa, sb = a.state(T, A), b.state(T, A)
    assert sa.positions == sb.positions
    assert sa.cash == sb.cash and sa.fees == sb.fees
    assert [k for k in kinds(a)] == [k for k in kinds(b)]
    a.ledger.close()
    b.ledger.close()


# -- isolation, integrity, invariants -------------------------------------------------------------


def test_other_tenant_cannot_load_account(eng):
    practice(eng)
    with pytest.raises(LedgerError):
        eng.state("tenant-b", A)


def test_idempotency_keys_are_scoped_per_tenant(eng):
    practice(eng, tenant="tenant-a")
    practice(eng, tenant="tenant-b")
    oa, _ = eng.submit(
        "tenant-a", A, buy(eng, "syn:alpha", "1", 40, tenant="tenant-a"), at_decision(eng, 40), "k"
    )
    ob, _ = eng.submit(
        "tenant-b", A, buy(eng, "syn:alpha", "1", 40, tenant="tenant-b"), at_decision(eng, 40), "k"
    )
    assert oa and ob and oa != ob


def test_tampered_event_fails_chain_and_load(tmp_path):
    e = build_engine(tmp_path / "l.sqlite")
    practice(e)
    e.ledger.close()
    con = sqlite3.connect(tmp_path / "l.sqlite")
    con.execute(
        "UPDATE events SET payload = replace(payload, '1000.00', '9000.00') WHERE kind = 'DEPOSIT'"
    )
    con.commit()
    con.close()
    e2 = build_engine(tmp_path / "l.sqlite")
    with pytest.raises(ReconciliationError):
        e2.ledger.verify_chain()
    with pytest.raises(ReconciliationError):
        e2.state(T, A)
    e2.ledger.close()


def test_tampered_snapshot_fails_reconciliation(tmp_path):
    e = build_engine(tmp_path / "l.sqlite")
    practice(e)
    e.ledger.close()
    con = sqlite3.connect(tmp_path / "l.sqlite")
    con.execute("UPDATE snapshots SET state_hash = 'x'")
    con.commit()
    con.close()
    e2 = build_engine(tmp_path / "l.sqlite")
    with pytest.raises(ReconciliationError):
        e2.state(T, A)
    e2.ledger.close()


def test_live_mode_cannot_open(eng):
    with pytest.raises((ValueError, InvariantError)):  # refused by the ledger before any write
        eng.open_account(T, "live-acct", "LIVE", at_decision(eng, 0))
    from axiom.execution.state import AccountState, apply

    with pytest.raises(InvariantError):  # and by the state fold itself (replay of a forged event)
        apply(
            AccountState("live-acct", T, "LIVE"),
            {"kind": "ACCOUNT_OPENED", "payload": {"base_currency": "CAD"}},
        )
    assert eng.ledger.accounts() == []


def test_back_dating_is_refused(eng):
    practice(eng)
    with pytest.raises(EngineError):
        eng.deposit(T, A, "CAD", D("1"), at_decision(eng, 0) - timedelta(days=1), "late")


def test_invariant_failure_rolls_back_the_whole_command(eng):
    practice(eng)
    n = len(eng.ledger.events(T, A))
    st = eng.state(T, A)
    with pytest.raises(
        InvariantError
    ):  # second draft would make CAD negative -> nothing is written
        eng._commit(
            st,
            [
                ("DEPOSIT", {"currency": "CAD", "amount": "5.00"}),
                (
                    "FX_CONVERTED",
                    {
                        "from_currency": "CAD",
                        "from_amount": "5000.00",
                        "to_currency": "USD",
                        "to_amount": "3996.00",  # (5000.00 - 5.00) / 1.25: a valid conversion
                        "rate": "1.25",
                        "rate_quote": "CAD_PER_USD",
                        "fee": "5.00",
                        "fee_currency": "CAD",
                    },
                ),
            ],
            at_decision(eng, 1),
            "bad",
        )
    assert len(eng.ledger.events(T, A)) == n
    assert eng.state(T, A).bucket("CAD").available == D("1000.00")


def test_fx_conversion_identity_is_enforced(eng):
    practice(eng)
    st = eng.state(T, A)
    good = {
        "from_currency": "CAD",
        "from_amount": "100.00",
        "to_currency": "USD",
        "to_amount": "79.76",  # (100.00 - 0.30 CAD fee) / 1.25 CAD per USD
        "rate": "1.25",
        "rate_quote": "CAD_PER_USD",
        "fee": "0.30",
        "fee_currency": "CAD",
    }
    bad = [
        {**good, "to_amount": "80.00"},  # ignores the fee
        {**good, "to_amount": "125.00"},  # multiplies instead of divides (money creation)
        {**good, "fee_currency": "USD"},
        {k: v for k, v in good.items() if k != "rate_quote"},
    ]
    for i, payload in enumerate(bad):
        with pytest.raises(InvariantError, match="FX"):
            eng._commit(st, [("FX_CONVERTED", payload)], at_decision(eng, 1), f"fx-bad-{i}")
    assert eng.state(T, A).bucket("CAD").available == D("1000.00")
    st = eng._commit(st, [("FX_CONVERTED", good)], at_decision(eng, 1), "fx-good")[0]
    assert st.bucket("CAD").available == D("900.00") and st.bucket("USD").available == D("79.76")
    assert D(st.fees["CAD"]) == D("0.30")


def test_real_data_allowlist_excludes_fixture_model(eng):
    practice(eng)
    intent = dataclasses.replace(buy(eng, "syn:alpha", "1", 40), data_evidence="REAL")
    oid, res = eng.submit(T, A, intent, at_decision(eng, 40), "real")
    assert oid is None and "REGISTRY_MODEL_UNAVAILABLE" in res.codes()
