"""Probabilistic and Deflated Sharpe ratios (Bailey & López de Prado 2012, 2014).

All Sharpe ratios here are *per period* (not annualised). ``kurt`` is raw (non-excess)
kurtosis, so a normal distribution has kurt = 3.
"""

from __future__ import annotations

import numpy as np
from scipy import stats

EULER_GAMMA = 0.5772156649015329


def sharpe(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    sd = x.std(ddof=1)
    return float(x.mean() / sd) if sd > 0 else float("nan")


def _sr_std(sr: float, n: int, skew: float, kurt: float) -> float:
    var = (1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr**2) / (n - 1)
    return float(np.sqrt(max(var, 1e-300)))


def probabilistic_sharpe_ratio(
    sr: float, n: int, skew: float, kurt: float, sr_benchmark: float = 0.0
) -> float:
    """P(true SR > sr_benchmark) given the observed per-period SR and higher moments."""
    return float(stats.norm.cdf((sr - sr_benchmark) / _sr_std(sr, n, skew, kurt)))


def expected_max_sharpe(n_trials: int, var_trials_sr: float) -> float:
    """Expected maximum of N independent per-period SR estimates under the null SR = 0."""
    if n_trials < 1:
        raise ValueError("n_trials >= 1")
    if n_trials == 1:
        return 0.0
    g = EULER_GAMMA
    z1 = stats.norm.ppf(1.0 - 1.0 / n_trials)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n_trials * np.e))
    return float(np.sqrt(var_trials_sr) * ((1.0 - g) * z1 + g * z2))


def deflated_sharpe_ratio(x: np.ndarray, n_trials: int, var_trials_sr: float) -> dict[str, float]:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    sr = sharpe(x)
    sk = float(stats.skew(x))
    ku = float(stats.kurtosis(x, fisher=False))
    sr0 = expected_max_sharpe(n_trials, var_trials_sr)
    return {
        "sr_per_period": sr,
        "sr0_per_period": sr0,
        "n": n,
        "skew": sk,
        "kurtosis": ku,
        "psr_vs_0": probabilistic_sharpe_ratio(sr, n, sk, ku, 0.0),
        "dsr": probabilistic_sharpe_ratio(sr, n, sk, ku, sr0),
        "n_trials": n_trials,
    }
