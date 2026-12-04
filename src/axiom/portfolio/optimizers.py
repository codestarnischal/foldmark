"""Long-only, fully funded portfolio construction (cash = 1 − Σw, never negative).

* ``min_variance``      — min wᵀΣw s.t. w ≥ 0, Σw = 1 (or ≤ cap per asset).
* ``inverse_volatility``— w ∝ 1/σ_i.
* ``growth_optimal``    — max (1/S) Σ_s log(1 + r_f + wᵀ(R_s − r_f)) − cost, s.t. w ≥ 0, Σw ≤ 1.
  Scenarios ``R_s`` are simple returns over the decision horizon (e.g. bootstrap or model
  draws); the objective is the empirical expected log growth (Kelly). ``fraction`` < 1 applies
  fractional Kelly by shrinking towards cash, the standard hedge against estimation error.
  Positivity of terminal wealth holds on the scenario support because w ≥ 0, Σw ≤ 1 and each
  R_s > −1.
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import minimize


def inverse_volatility(sigma: np.ndarray) -> np.ndarray:
    s = np.asarray(sigma, dtype=float)
    if np.any(s <= 0) or not np.all(np.isfinite(s)):
        raise ValueError("volatilities must be positive and finite")
    w = 1.0 / s
    return w / w.sum()


def min_variance(cov: np.ndarray, max_weight: float = 1.0) -> np.ndarray:
    p = cov.shape[0]
    if max_weight * p < 1 - 1e-12:
        raise ValueError("max_weight too small for a fully invested portfolio")
    x0 = np.full(p, 1.0 / p)
    res = minimize(
        lambda w: w @ cov @ w,
        x0,
        jac=lambda w: 2 * cov @ w,
        method="SLSQP",
        bounds=[(0.0, max_weight)] * p,
        constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1.0, "jac": lambda w: np.ones(p)}],
        options={"ftol": 1e-14, "maxiter": 500},
    )
    if not res.success:
        raise RuntimeError(f"min_variance failed: {res.message}")
    w = np.clip(res.x, 0.0, max_weight)
    return w / w.sum()


def growth_optimal(
    scenarios: np.ndarray,
    rf: float = 0.0,
    *,
    max_weight: float = 1.0,
    fraction: float = 1.0,
    w_prev: np.ndarray | None = None,
    cost_rate: float = 0.0,
) -> np.ndarray:
    """Empirical Kelly weights (long-only, unlevered), optionally net of linear trading costs.

    Costs enter as −cost_rate·Σ|w − w_prev| (a fraction of wealth), smoothed for the solver.

    Known limitation (audit, 2026-12-04): ``fraction`` scales the cost-aware full-Kelly solution
    *after* optimisation, so with cost_rate > 0 the costs are not evaluated at the returned
    weights. Correct before using fractional Kelly with costs in any experiment.
    """
    R = np.asarray(scenarios, dtype=float)
    if np.any(R <= -1):
        raise ValueError("scenario returns must exceed -100%")
    _S, p = R.shape
    X = R - rf
    wp = np.zeros(p) if w_prev is None else np.asarray(w_prev, dtype=float)
    eps = 1e-10

    def obj(w: np.ndarray) -> float:
        g = 1.0 + rf + X @ w
        c = cost_rate * np.sum(np.sqrt((w - wp) ** 2 + eps))
        return -(np.mean(np.log(np.maximum(g, 1e-12))) - c)

    def grad(w: np.ndarray) -> np.ndarray:
        g = 1.0 + rf + X @ w
        dc = cost_rate * (w - wp) / np.sqrt((w - wp) ** 2 + eps)
        return -((X / np.maximum(g, 1e-12)[:, None]).mean(axis=0) - dc)

    x0 = np.full(p, 1.0 / (p + 1))
    res = minimize(
        obj,
        x0,
        jac=grad,
        method="SLSQP",
        bounds=[(0.0, max_weight)] * p,
        constraints=[
            {"type": "ineq", "fun": lambda w: 1.0 - w.sum(), "jac": lambda w: -np.ones(p)}
        ],
        options={"ftol": 1e-13, "maxiter": 1000},
    )
    if not res.success:
        raise RuntimeError(f"growth_optimal failed: {res.message}")
    w = np.clip(res.x, 0.0, max_weight)
    if w.sum() > 1.0:
        w = w / w.sum()
    return fraction * w
