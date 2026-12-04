"""Backtest accounting with SYNTHETIC data and hand-computed expected outcomes."""

import numpy as np
import pandas as pd
import pytest

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import (
    BacktestConfig,
    DataGapError,
    HistoryView,
    LookaheadError,
    MarketData,
    Strategy,
    run_backtest,
)
from axiom.portfolio.rules import CashOnly
from tests.conftest import make_data


class Fixed(Strategy):
    """Emit fixed weights at chosen decision positions (None otherwise)."""

    def __init__(self, w, at=None, name="fixed"):
        self.w = np.asarray(w, dtype=float)
        self.at = at
        self.name = name
        self.calls = 0

    def target_weights(self, view: HistoryView):
        self.calls += 1
        pos = len(view.dates) - 1
        if self.at is not None and pos not in self.at:
            return None
        return self.w


def cfg(limits, bps=0.0, lag=1, schedule="daily"):
    return BacktestConfig(
        cost_model=CostModel.flat(bps), execution_lag=lag, schedule=schedule, risk_limits=limits
    )


def test_lag_zero_is_forbidden():
    with pytest.raises(LookaheadError):
        BacktestConfig(execution_lag=0)


def test_single_asset_next_close_execution_and_cost_fixed_point(limits):
    k_bps = 10.0
    k = k_bps / 1e4
    data = make_data([[0.10], [0.20], [0.05], [-0.10]])
    res = run_backtest(Fixed([1.0]), data, cfg(limits, bps=k_bps))
    # t0: cash; decision -> execute at t1 close (day-1 return of +20% NOT earned).
    assert res.wealth.iloc[0] == pytest.approx(1.0)
    assert res.wealth.iloc[1] == pytest.approx(1.0 / (1.0 + k))
    assert res.wealth.iloc[3] == pytest.approx(1.0 / (1.0 + k) * 1.05 * 0.90)
    assert res.cost_fraction.iloc[1] == pytest.approx(k / (1 + k))
    # Later identical targets require no trade -> no cost.
    assert res.cost_fraction.iloc[2:].sum() == pytest.approx(0.0)


def test_cash_accrual(limits):
    data = make_data(np.zeros((10, 1)), cash=0.001)
    res = run_backtest(CashOnly(), data, cfg(limits))
    assert res.wealth.iloc[-1] == pytest.approx(1.001**10)


def test_drift_then_rebalance_turnover_and_cost(limits):
    r = [[0, 0], [0, 0], [0.10, -0.10], [0, 0]]
    data = make_data(r)
    res = run_backtest(Fixed([0.5, 0.5], at={0, 2}), data, cfg(limits, bps=10.0))
    # After t2 drift: holdings 0.55 / 0.45 (wealth 1.0). Rebalance at t3 trades 0.05 + 0.05.
    assert res.weights.iloc[2].to_numpy() == pytest.approx([0.55, 0.45])
    assert res.turnover.iloc[3] == pytest.approx(0.10, rel=1e-6)
    v1 = 1.0 / 1.001  # initial purchase from cash at t1
    assert res.wealth.iloc[1] == pytest.approx(v1)
    assert res.wealth.iloc[3] == pytest.approx(v1 * (1.0 - 0.001 * 0.10), rel=1e-12)
    assert res.weights.iloc[3].to_numpy() == pytest.approx([0.5, 0.5])


def test_weights_and_cash_are_consistent(limits, rng):
    R = rng.normal(0.0005, 0.02, size=(300, 5))
    data = make_data(R, cash=0.0001)

    class RandomW(Strategy):
        name = "random"

        def __init__(self):
            self.g = np.random.default_rng(7)

        def target_weights(self, view):
            w = self.g.random(5)
            return w / w.sum() * self.g.uniform(0.2, 1.0)

    res = run_backtest(RandomW(), data, cfg(limits, bps=25.0, schedule="month_end"))
    total = res.weights.sum(axis=1) + res.cash_weight
    assert np.allclose(total, 1.0)
    assert (res.cash_weight >= -1e-12).all()
    assert (res.weights >= -1e-12).all().all()


def test_missing_return_on_held_position_fails_closed(limits):
    data = make_data([[0.0], [0.0], [np.nan], [0.0]])
    with pytest.raises(DataGapError):
        run_backtest(Fixed([1.0], at={0}), data, cfg(limits))


def test_risk_veto_blocks_leverage_and_logs_reason(limits):
    data = make_data(np.zeros((5, 2)))
    res = run_backtest(Fixed([0.8, 0.8], at={0}), data, cfg(limits))
    assert res.trade_log.empty
    assert res.decision_log["risk_decision"].iloc[0] == "VETOED"
    assert "GROSS_EXPOSURE_ABOVE_LIMIT" in res.decision_log["reasons"].iloc[0]
    assert res.wealth.iloc[-1] == pytest.approx(1.0)


def test_stale_data_veto(limits):
    data = make_data([[0.0, np.nan], [0.0, 0.0], [0.0, 0.0]])
    res = run_backtest(Fixed([0.0, 1.0], at={0}), data, cfg(limits))
    assert "STALE_OR_MISSING_DATA" in res.decision_log["reasons"].iloc[0]


def test_unset_limits_veto_everything():
    data = make_data(np.zeros((3, 1)))
    res = run_backtest(Fixed([1.0], at={0}), data, BacktestConfig(schedule="daily"))
    assert res.decision_log["reasons"].iloc[0] == "LIMITS_UNSET"


def test_history_view_is_truncated_and_read_only():
    data = make_data(np.arange(20, dtype=float).reshape(10, 2) / 100)
    me = np.array([9])
    lr = np.log1p(data.returns.to_numpy())
    v = HistoryView(data, 4, me, lr)
    assert v.returns.shape == (5, 2) and v.date == data.dates[4]
    assert len(v.month_end_pos) == 0
    with pytest.raises(ValueError):
        v.returns[0, 0] = 1.0
    assert not hasattr(v, "_data")


def test_month_end_schedule_decides_on_last_session_of_month(limits):
    data = make_data(np.zeros((70, 1)), start="2000-01-03")
    s = Fixed([1.0])
    res = run_backtest(s, data, cfg(limits, schedule="month_end"))
    dd = pd.DatetimeIndex(res.decision_log["decision_date"])
    assert list(dd.strftime("%Y-%m-%d")) == ["2000-01-31", "2000-02-29", "2000-03-31"]
    assert list(pd.DatetimeIndex(res.decision_log["execution_date"]).strftime("%Y-%m-%d")) == [
        "2000-02-01",
        "2000-03-01",
        "2000-04-03",
    ]


def test_marketdata_validation():
    idx = pd.bdate_range("2000-01-03", periods=3)
    with pytest.raises(ValueError):
        MarketData(pd.DataFrame({"a": [0, 0, 0]}, index=idx), pd.Series([0, np.nan, 0], index=idx))
