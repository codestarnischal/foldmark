import numpy as np
import pytest

from axiom.portfolio.estimators import ledoit_wolf
from axiom.portfolio.optimizers import growth_optimal, inverse_volatility, min_variance


def test_ledoit_wolf_properties():
    rng = np.random.default_rng(0)
    p = 20
    X = rng.normal(size=(30, p))  # n close to p: sample covariance is ill-conditioned
    S_star, d = ledoit_wolf(X)
    assert 0 < d <= 1
    assert np.all(np.linalg.eigvalsh(S_star) > 0)
    S = np.cov(X.T, bias=True)
    assert np.linalg.cond(S_star) < np.linalg.cond(S)
    # Large samples: shrinkage vanishes.
    Xl = rng.normal(size=(20000, 5)) @ np.diag([1, 2, 3, 4, 5])
    _, dl = ledoit_wolf(Xl)
    assert dl < 0.01


def test_ledoit_wolf_beats_sample_in_frobenius_risk():
    rng = np.random.default_rng(1)
    p, n = 30, 40
    true = np.diag(np.linspace(1, 3, p))
    L = np.linalg.cholesky(true)
    e_lw, e_s = [], []
    for _ in range(50):
        X = rng.normal(size=(n, p)) @ L.T
        S_star, _ = ledoit_wolf(X)
        e_lw.append(np.sum((S_star - true) ** 2))
        e_s.append(np.sum((np.cov(X.T, bias=True) - true) ** 2))
    assert np.mean(e_lw) < np.mean(e_s)


def test_min_variance_two_assets_closed_form():
    s1, s2, rho = 0.1, 0.2, 0.3
    cov = np.array([[s1**2, rho * s1 * s2], [rho * s1 * s2, s2**2]])
    w = min_variance(cov)
    w1 = (s2**2 - rho * s1 * s2) / (s1**2 + s2**2 - 2 * rho * s1 * s2)
    assert w[0] == pytest.approx(w1, abs=1e-6)
    assert w.sum() == pytest.approx(1.0) and np.all(w >= 0)


def test_inverse_vol():
    assert inverse_volatility(np.array([0.1, 0.2])).tolist() == pytest.approx([2 / 3, 1 / 3])
    with pytest.raises(ValueError):
        inverse_volatility(np.array([0.0, 0.1]))


def test_growth_optimal_matches_binary_kelly():
    # Two equally likely outcomes +u / -d (rf = 0): f* = (u - d) / (2 u d) when interior.
    u, d = 0.5, 0.3
    scen = np.array([[u], [-d]])
    f_star = (u - d) / (2 * u * d)
    w = growth_optimal(scen)
    assert w[0] == pytest.approx(min(f_star, 1.0), abs=1e-5)
    assert growth_optimal(scen, fraction=0.5)[0] == pytest.approx(0.5 * min(f_star, 1.0), abs=1e-5)


def test_growth_optimal_prefers_cash_for_negative_edge_and_respects_constraints():
    rng = np.random.default_rng(2)
    scen = rng.normal(-0.01, 0.05, size=(2000, 3))
    w = growth_optimal(scen, rf=0.001)
    assert np.all(w >= 0) and w.sum() <= 1 + 1e-9
    assert w.sum() < 0.05
    good = rng.normal(0.02, 0.05, size=(2000, 3))
    w2 = growth_optimal(good, rf=0.0, max_weight=0.4)
    assert np.all(w2 <= 0.4 + 1e-9) and w2.sum() <= 1 + 1e-9


def test_growth_optimal_costs_create_no_trade_region():
    scen = np.array([[0.5], [-0.3]])
    w_free = growth_optimal(scen, w_prev=np.array([0.5]))
    w_cost = growth_optimal(scen, w_prev=np.array([0.5]), cost_rate=0.05)
    assert abs(w_cost[0] - 0.5) < abs(w_free[0] - 0.5)
