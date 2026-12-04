"""Covariance estimation: Ledoit & Wolf (2004) shrinkage towards a scaled identity."""

from __future__ import annotations

import numpy as np


def ledoit_wolf(X: np.ndarray) -> tuple[np.ndarray, float]:
    """Shrunk covariance S* = δ μ I + (1 − δ) S of de-meaned rows ``X`` (n × p).

    Uses the 2004 JMVA estimator: μ = tr(S)/p, d² = ||S − μI||²_F / p,
    b̄² = (1/n²) Σ_k ||x_k x_kᵀ − S||²_F / p, b² = min(b̄², d²), δ = b²/d².
    S is the MLE (divide by n). Returns (S*, δ).
    """
    X = np.asarray(X, dtype=float)
    n, p = X.shape
    X = X - X.mean(axis=0)
    S = X.T @ X / n
    mu = np.trace(S) / p
    d2 = np.sum((S - mu * np.eye(p)) ** 2) / p
    # Σ_k ||x_k x_kᵀ − S||²_F = Σ_k ||x_k||⁴ − n ||S||²_F
    row_sq = np.sum(X**2, axis=1)
    b2_bar = (np.sum(row_sq**2) - n * np.sum(S**2)) / (n**2 * p)
    b2 = min(b2_bar, d2)
    delta = float(b2 / d2) if d2 > 0 else 1.0
    return delta * mu * np.eye(p) + (1 - delta) * S, delta
