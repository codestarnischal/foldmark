"""Stationary bootstrap (Politis & Romano, 1994) for dependent time series.

Blocks start at uniform positions and have geometric lengths with mean ``mean_block``;
indices wrap circularly. The mean block length is preregistered per experiment rather than
tuned on the evaluation data.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def stationary_bootstrap_indices(
    n: int, mean_block: float, n_boot: int, rng: np.random.Generator
) -> np.ndarray:
    if n < 2 or mean_block < 1:
        raise ValueError("need n >= 2 and mean_block >= 1")
    p = 1.0 / mean_block
    idx = np.empty((n_boot, n), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n, size=n_boot)
    new_block = rng.random((n_boot, n)) < p
    starts = rng.integers(0, n, size=(n_boot, n))
    for t in range(1, n):
        idx[:, t] = np.where(new_block[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return idx


@dataclass(frozen=True)
class BootstrapMeanTest:
    estimate: float  # sample mean (per period)
    p_value_one_sided: float  # H0: mean <= 0 vs H1: mean > 0
    ci_low: float
    ci_high: float
    n: int
    n_boot: int
    mean_block: float


def bootstrap_mean_test(
    x: np.ndarray, *, mean_block: float, n_boot: int, seed: int, ci: float = 0.95, chunk: int = 250
) -> BootstrapMeanTest:
    """One-sided test of a positive mean using the centred stationary bootstrap.

    p = P*( mean(x*) - mean(x) >= mean(x) ), the bootstrap distribution of the centred mean
    approximating the null distribution. The percentile CI is for the mean itself.
    """
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    done = 0
    while done < n_boot:
        b = min(chunk, n_boot - done)
        idx = stationary_bootstrap_indices(n, mean_block, b, rng)
        means[done : done + b] = x[idx].mean(axis=1)
        done += b
    m = float(x.mean())
    p = float((np.sum(means - m >= m) + 1) / (n_boot + 1))
    a = (1 - ci) / 2
    return BootstrapMeanTest(
        m, p, float(np.quantile(means, a)), float(np.quantile(means, 1 - a)), n, n_boot, mean_block
    )
