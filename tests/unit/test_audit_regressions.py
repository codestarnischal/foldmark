"""Regression tests for the pre-run adversarial audit findings (2026-12-04)."""

import itertools

import numpy as np
import pandas as pd
import pytest

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import BacktestConfig, HistoryView, Strategy, run_backtest
from axiom.backtest.metrics import max_drawdown
from axiom.experiments import trend, xs_momentum
from axiom.experiments.common import count_threshold_pass, run_from_period_start
from axiom.experiments.market import daily_cash_from_monthly
from axiom.portfolio.rules import BuyAndHold, EqualWeight
from tests.conftest import make_data


def test_history_view_has_no_base_reference_to_future_rows():
    d = make_data(np.zeros((10, 2)))
    v = HistoryView(d, 3, np.array([9]), np.log1p(d.returns.to_numpy()))
    for arr in (v.returns, v.log_returns, v.cash_returns, v.month_end_pos):
        assert arr.base is None or arr.base.shape[0] <= 4


def test_count_threshold_two_thirds():
    assert count_threshold_pass(6, 9, {"min_count": 6, "of": 9})
    assert count_threshold_pass(2, 3, {"min_count": 2, "of": 3})
    assert not count_threshold_pass(5, 9, {"min_count": 6, "of": 9})
    with pytest.raises(ValueError):
        count_threshold_pass(6, 10, {"min_count": 6, "of": 9})


def _literal_exp1(c):
    if all(c.values()):
        return "candidate for paper"
    if (not c["A1"] or not c["A6"]) and c["A2"] and c["A3"] and c["A5"]:
        return "retain for research"
    return "reject"


def test_exp1_decision_truth_table():
    keys = ["A1", "A2", "A3", "A4", "A5", "A6"]
    for bits in itertools.product([True, False], repeat=6):
        c = dict(zip(keys, bits, strict=True))
        assert xs_momentum.decide(c) == _literal_exp1(c)
    only_a4 = {k: k != "A4" for k in keys}
    assert xs_momentum.decide(only_a4) == "reject"  # audit counter-example
    only_a1 = {k: k != "A1" for k in keys}
    assert xs_momentum.decide(only_a1) == "retain for research"


def test_exp2_decision_truth_table():
    keys = ["B1", "B2", "B3", "B4", "B5"]
    for bits in itertools.product([True, False], repeat=5):
        c = dict(zip(keys, bits, strict=True))
        exp = (
            "candidate risk overlay for paper"
            if all(bits)
            else "retain for research"
            if c["B1"] and c["B4"] and (not c["B2"] or not c["B3"])
            else "reject"
        )
        assert trend.decide(c) == exp
    assert trend.decide({k: k != "B5" for k in keys}) == "reject"


def test_max_drawdown_counts_first_session_loss():
    idx = pd.bdate_range("2000-01-03", periods=4)
    w = (1 + pd.Series([-0.10, 0.0, 0.0, 0.01], index=idx)).cumprod()
    mdd, peak, trough, _ = max_drawdown(w)
    assert mdd == pytest.approx(-0.10) and peak is None and trough == idx[0]


def test_buy_and_hold_skips_stale_data_then_buys_and_is_reusable(limits):
    R = np.zeros((70, 1))
    R[20, 0] = np.nan  # 2000-01-31 (first month end) has no data -> no target that month
    data = make_data(R, start="2000-01-03")
    assert data.dates[20] == pd.Timestamp("2000-01-31")
    s = BuyAndHold({"a0": 1.0})
    cfg = BacktestConfig(cost_model=CostModel.flat(0), risk_limits=limits)
    res = run_backtest(s, data, cfg)
    assert pd.Timestamp(res.decision_log["decision_date"].iloc[0]) == pd.Timestamp("2000-02-29")
    assert len(res.trade_log) == 1 and res.weights["a0"].iloc[-1] == pytest.approx(1.0)
    res2 = run_backtest(s, data, cfg)  # same instance reused: still invests
    assert len(res2.trade_log) == 1 and res2.weights["a0"].iloc[-1] == pytest.approx(1.0)


def test_trade_once_strategy_retries_after_risk_veto(limits):
    class Once(Strategy):
        trade_once = True
        name = "once"

        def __init__(self):
            self.calls = 0

        def target_weights(self, view):
            self.calls += 1
            return np.array([1.5]) if self.calls == 1 else np.array([1.0])  # first: leverage

    data = make_data(np.zeros((70, 1)), start="2000-01-03")
    res = run_backtest(
        Once(), data, BacktestConfig(cost_model=CostModel.flat(0), risk_limits=limits)
    )
    assert list(res.decision_log["risk_decision"]) == ["VETOED", "APPROVED"]
    assert len(res.trade_log) == 1


def test_fixed_fee_relative_to_period_start_wealth(limits):
    rng = np.random.default_rng(0)
    R = rng.normal(0.002, 0.01, size=(2600, 3))  # wealth grows a lot over ~10 years
    data = make_data(R, start="1990-01-01")
    spec = {
        "execution": {
            "execution_lag_sessions": 1,
            "schedule": "month_end",
            "first_decision": "1990-01-01",
        }
    }
    cost = CostModel(fixed_fee=10.0, notional_capital=10_000.0)  # 0.1% of notional per trade
    period = ["1999-01-01", "1999-12-31"]
    r = run_from_period_start(EqualWeight(), data, spec, cost, limits, period)
    first_trade = r.trade_log.iloc[0]
    assert pd.Timestamp(first_trade["execution_date"]) < pd.Timestamp("1999-01-05")
    assert r.wealth.loc[:"1998-12-31"].iloc[-1] == pytest.approx(1.0)
    assert first_trade["cost_fraction"] == pytest.approx(3 * 0.001, rel=1e-6)


def test_daily_cash_from_monthly_compounds_exactly():
    sessions = pd.bdate_range("2001-01-01", "2001-03-30")
    rf_m = pd.Series(
        [0.004, 0.003, 0.0035], index=pd.to_datetime(["2001-01-31", "2001-02-28", "2001-03-31"])
    )
    d = daily_cash_from_monthly(sessions, rf_m)
    comp = (1 + d).groupby(sessions.month).prod() - 1
    assert comp.to_numpy() == pytest.approx(rf_m.to_numpy(), rel=1e-12)
    with pytest.raises(ValueError):
        daily_cash_from_monthly(pd.bdate_range("2001-01-01", "2001-03-15"), rf_m)


def test_prereg_timestamp_after_commit_is_flagged():
    from axiom.experiments.governance import prereg_timestamp_warnings

    spec = {
        "created_at_utc": "2026-12-04T18:30:24Z",
        "amendments": [{"date_utc": "2026-12-04T18:55:00Z"}],
    }
    w = prereg_timestamp_warnings(spec, "2026-12-04T18:46:19+00:00")
    assert len(w) == 1 and "amendments[0].date_utc" in w[0]
    assert (
        prereg_timestamp_warnings(
            {"created_at_utc": "2026-12-04T18:30:24Z"}, "2026-12-04T18:46:19+00:00"
        )
        == []
    )
