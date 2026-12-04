"""Property test: no strategy's decision at date d depends on data after d (SYNTHETIC data)."""

import numpy as np
import pytest

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import BacktestConfig, MarketData, run_backtest
from axiom.portfolio.rules import (
    BuyAndHold,
    CashOnly,
    CrossSectionalMomentum,
    EqualWeight,
    HistoricalMeanRanking,
    TrendFilter,
    top_k_equal_weight,
)
from tests.conftest import make_data


def strategies():
    return [
        CashOnly(),
        BuyAndHold({"a0": 1.0}),
        EqualWeight(),
        CrossSectionalMomentum(12, 0, 2),
        CrossSectionalMomentum(6, 1, 3),
        CrossSectionalMomentum(1, 0, 1),
        HistoricalMeanRanking(2, min_months=12),
        TrendFilter("a1", 10),
    ]


@pytest.mark.parametrize("idx", range(8))
def test_future_perturbation_invariance(idx, limits):
    rng = np.random.default_rng(100 + idx)
    T, N = 900, 6
    R = rng.normal(0.0004, 0.015, size=(T, N))
    data = make_data(R, cash=0.0001)
    cut = 600
    R2 = R.copy()
    R2[cut + 1 :] = rng.normal(-0.01, 0.05, size=(T - cut - 1, N))  # rewrite the future
    data2 = MarketData(data.returns.copy(), data.cash_returns.copy())
    data2.returns.iloc[:, :] = R2
    cfg = BacktestConfig(cost_model=CostModel.flat(10), risk_limits=limits)
    a = run_backtest(strategies()[idx], data, cfg)
    b = run_backtest(strategies()[idx], data2, cfg)
    cut_date = data.dates[cut]
    assert np.array_equal(a.wealth.loc[:cut_date].to_numpy(), b.wealth.loc[:cut_date].to_numpy())
    da = a.decision_log[a.decision_log["decision_date"] <= cut_date]
    db = b.decision_log[b.decision_log["decision_date"] <= cut_date]
    wcols = [c for c in da.columns if c.startswith("w:")]
    assert np.array_equal(da[wcols].to_numpy(), db[wcols].to_numpy())


def test_top_k_selection_and_ties():
    s = np.array([0.1, 0.3, 0.3, np.nan, 0.2])
    elig = np.array([True, True, True, True, True])
    w = top_k_equal_weight(s, elig, 2)
    assert w.tolist() == [0, 0.5, 0.5, 0, 0]  # stable tie-break by order
    assert top_k_equal_weight(s, elig, 5) is None  # only 4 valid signals -> no trade
    elig2 = np.array([True, False, True, True, True])
    assert top_k_equal_weight(s, elig2, 2).tolist() == [0, 0, 0.5, 0, 0.5]


def test_momentum_picks_known_winner(limits):
    T = 400
    R = np.zeros((T, 3))
    R[:, 2] = 0.002  # a2 always rises
    R[:, 0] = -0.001
    data = make_data(R)
    res = run_backtest(
        CrossSectionalMomentum(6, 0, 1),
        data,
        BacktestConfig(cost_model=CostModel.flat(0), risk_limits=limits),
    )
    first = res.decision_log.iloc[0]
    assert first["w:a2"] == 1.0 and first["w:a0"] == 0.0


def test_trend_filter_goes_to_cash_in_downtrend(limits):
    T = 400
    R = np.full((T, 1), -0.001)
    data = make_data(R, cash=0.0001)
    res = run_backtest(
        TrendFilter("a0", 6), data, BacktestConfig(cost_model=CostModel.flat(0), risk_limits=limits)
    )
    assert (res.decision_log["w:a0"] == 0.0).all()
    assert res.wealth.iloc[-1] == pytest.approx(1.0001**T)
