import numpy as np
import pandas as pd
import pytest

from axiom.backtest.metrics import max_drawdown, performance, to_monthly
from axiom.risk.engine import RiskLimits, check_target_weights
from axiom.stats.bootstrap import bootstrap_mean_test, stationary_bootstrap_indices
from axiom.stats.inference import holm_adjust, newey_west_tstat, ols_alpha_beta
from axiom.stats.sharpe import (
    deflated_sharpe_ratio,
    expected_max_sharpe,
    probabilistic_sharpe_ratio,
)


def test_bootstrap_indices_mean_block_length():
    rng = np.random.default_rng(0)
    idx = stationary_bootstrap_indices(5000, 20.0, 4, rng)
    breaks = (np.diff(idx, axis=1) != 1) & ~((idx[:, :-1] == 4999) & (idx[:, 1:] == 0))
    mean_len = idx.shape[1] / (breaks.sum(axis=1).mean() + 1)
    assert 16 < mean_len < 25
    assert idx.min() >= 0 and idx.max() < 5000


def test_bootstrap_test_power_and_size():
    rng = np.random.default_rng(1)
    pos = rng.normal(0.2, 1.0, 1000)
    assert bootstrap_mean_test(pos, mean_block=10, n_boot=999, seed=1).p_value_one_sided < 0.01
    zero = rng.normal(0.0, 1.0, 1000) - 0.0
    zero = zero - zero.mean() - 0.01  # slightly negative mean
    assert bootstrap_mean_test(zero, mean_block=10, n_boot=999, seed=1).p_value_one_sided > 0.5
    a = bootstrap_mean_test(pos, mean_block=10, n_boot=500, seed=3)
    b = bootstrap_mean_test(pos, mean_block=10, n_boot=500, seed=3)
    assert a == b


def test_psr_dsr_properties():
    assert probabilistic_sharpe_ratio(0.0, 100, 0.0, 3.0, 0.0) == pytest.approx(0.5)
    assert expected_max_sharpe(1, 0.01) == 0.0
    assert expected_max_sharpe(100, 0.01) > expected_max_sharpe(10, 0.01) > 0
    rng = np.random.default_rng(2)
    x = rng.normal(0.05, 1.0, 2000)
    d1 = deflated_sharpe_ratio(x, 1, 0.001)
    d50 = deflated_sharpe_ratio(x, 50, 0.001)
    assert d1["dsr"] == pytest.approx(d1["psr_vs_0"])
    assert d50["dsr"] < d1["dsr"]


def test_holm_and_newey_west():
    assert holm_adjust([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    x = np.array([1.0, 2.0, 3.0, 4.0])
    m, se, _t = newey_west_tstat(x, 0)
    assert m == 2.5 and se == pytest.approx(np.sqrt(x.var() / 4))


def test_ols_alpha_beta_recovers_line():
    x = np.linspace(-1, 1, 50)
    y = 0.01 + 1.5 * x
    r = ols_alpha_beta(y, x)
    assert r["alpha"] == pytest.approx(0.01) and r["beta"] == pytest.approx(1.5)


def test_max_drawdown_known():
    w = pd.Series([1, 1.2, 0.9, 1.3, 0.65], index=pd.bdate_range("2000-01-03", periods=5))
    mdd, peak, trough, _under = max_drawdown(w)
    assert mdd == pytest.approx(-0.5) and peak == w.index[3] and trough == w.index[4]


def test_performance_cagr_and_sharpe_on_known_series():
    idx = pd.bdate_range("2000-01-03", periods=505)
    r = pd.Series(0.0, index=idx)
    r.iloc[10] = 1.0  # wealth doubles once
    out = performance(r, pd.Series(0.0, index=idx))
    years = out["years"]
    assert out["cagr"] == pytest.approx(2 ** (1 / years) - 1)
    assert out["total_return"] == pytest.approx(1.0)
    m = to_monthly(r)
    assert m.iloc[0] == pytest.approx(1.0)


def test_risk_checks():
    lim = RiskLimits(version="t", mode="research", max_position_weight=0.4, max_positions=3)
    assert check_target_weights(np.array([0.3, 0.3, 0.3]), lim).approved
    assert not check_target_weights(np.array([0.5, 0.3]), lim).approved
    assert not check_target_weights(np.array([-0.1, 0.3]), lim).approved
    assert not check_target_weights(np.array([np.nan, 0.3]), lim).approved
    assert not check_target_weights(np.array([0.2, 0.2, 0.2, 0.2]), lim).approved
    assert not check_target_weights(np.array([0.3]), None).approved
    with pytest.raises(ValueError):
        RiskLimits(version="t", mode="live", max_position_weight=0.4, max_positions=3)
    with pytest.raises(ValueError):
        RiskLimits(
            version="t",
            mode="research",
            max_gross_exposure=1.5,
            max_position_weight=0.4,
            max_positions=3,
        )
