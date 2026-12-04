"""Small, dependency-free inference helpers."""

from __future__ import annotations

import numpy as np
from scipy import stats


def newey_west_tstat(x: np.ndarray, lags: int) -> tuple[float, float, float]:
    """(mean, HAC standard error, t-stat) for the mean with Bartlett-kernel Newey–West."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    e = x - x.mean()
    s = float(e @ e) / n
    for lag in range(1, lags + 1):
        w = 1.0 - lag / (lags + 1.0)
        s += 2.0 * w * float(e[lag:] @ e[:-lag]) / n
    se = np.sqrt(max(s, 0.0) / n)
    return float(x.mean()), float(se), float(x.mean() / se) if se > 0 else float("nan")


def holm_adjust(pvalues: list[float]) -> list[float]:
    """Holm–Bonferroni step-down adjusted p-values (FWER control)."""
    p = np.asarray(pvalues, dtype=float)
    m = len(p)
    order = np.argsort(p)
    adj = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p[i]))
        adj[i] = running
    return adj.tolist()


def ols_alpha_beta(y: np.ndarray, x: np.ndarray, hac_lags: int = 0) -> dict[str, float]:
    """OLS y = a + b x + e with Newey–West standard errors."""
    y = np.asarray(y, dtype=float)
    x = np.asarray(x, dtype=float)
    ok = np.isfinite(y) & np.isfinite(x)
    y, x = y[ok], x[ok]
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    xtx_inv = np.linalg.inv(X.T @ X)
    beta = xtx_inv @ X.T @ y
    u = y - X @ beta
    g = X * u[:, None]
    S = g.T @ g / n
    for lag in range(1, hac_lags + 1):
        w = 1.0 - lag / (hac_lags + 1.0)
        G = g[lag:].T @ g[:-lag] / n
        S += w * (G + G.T)
    V = n * xtx_inv @ S @ xtx_inv
    se = np.sqrt(np.diag(V))
    return {
        "alpha": float(beta[0]),
        "beta": float(beta[1]),
        "alpha_se": float(se[0]),
        "beta_se": float(se[1]),
        "alpha_t": float(beta[0] / se[0]),
        "n": n,
    }


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 3:
        return float("nan")
    return float(stats.spearmanr(a[ok], b[ok]).statistic)
