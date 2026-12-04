"""Causal predictive-distribution models for h-session log returns.

Every model produces, at forecast origin ``t`` (a session close), a distribution for
``y_{t,h} = Σ_{s=t+1}^{t+h} ℓ_s`` using only rows ≤ t. Parameters that are *fitted* (e.g. the
momentum loading) are estimated on purged training sets (labels ending before the test block).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from axiom.forecasting.distributions import LocationScale


def ewma_variance(log_ret: np.ndarray, lam: float, init_window: int = 60) -> np.ndarray:
    """EWMA daily variance σ²_t computed with data up to and including t (causal).

    σ²_t = λ σ²_{t-1} + (1-λ) ℓ_t²; initialised with the mean square of the first
    ``init_window`` rows (rows before that are NaN). Missing returns carry the previous value.
    """
    x = np.asarray(log_ret, dtype=float)
    T = x.shape[0]
    out = np.full(x.shape, np.nan)
    if T < init_window:
        return out
    v = np.nanmean(x[:init_window] ** 2, axis=0)
    out[init_window - 1] = v
    for t in range(init_window, T):
        sq = x[t] ** 2
        v = np.where(np.isnan(sq), v, lam * v + (1 - lam) * sq)
        out[t] = v
    return out


def h_period_labels(log_ret: np.ndarray, h: int) -> np.ndarray:
    """y[t] = sum of log returns over (t, t+h]; NaN where the window is incomplete or has a gap.

    A missing return makes only the windows that contain it NaN (audit finding: a plain cumsum
    propagated one NaN to every later label of that asset).
    """
    x = np.asarray(log_ret, dtype=float)
    miss = ~np.isfinite(x)
    zeros = np.zeros((1, *x.shape[1:]))
    c = np.vstack([zeros, np.cumsum(np.where(miss, 0.0, x), axis=0)])
    n = np.vstack([zeros, np.cumsum(miss, axis=0)])
    T = x.shape[0]
    y = np.full(x.shape, np.nan)
    if T > h:
        y[: T - h] = c[h + 1 : T + 1] - c[1 : T - h + 1]
        gap = (n[h + 1 : T + 1] - n[1 : T - h + 1]) > 0
        y[: T - h][gap] = np.nan
    return y


def expanding_mean_std(
    y: np.ndarray, origins: np.ndarray, h: int, min_obs: int
) -> tuple[np.ndarray, np.ndarray]:
    """Mean/std of *non-overlapping* past h-period labels fully observed by each origin.

    Labels y[s] (covering (s, s+h]) are usable at origin t only if s + h <= t. Non-overlapping
    sampling uses s ≡ t (mod h) so that the estimate is exactly reproducible at each origin.
    """
    n_assets = y.shape[1]
    mu = np.full((len(origins), n_assets), np.nan)
    sd = np.full((len(origins), n_assets), np.nan)
    for k, t in enumerate(origins):
        s = np.arange(t - h, -1, -h)  # s + h <= t, spaced by h
        if len(s) < min_obs:
            continue
        ys = y[s]
        mu[k] = np.nanmean(ys, axis=0)
        sd[k] = np.nanstd(ys, axis=0, ddof=1)
    return mu, sd


@dataclass(frozen=True)
class Forecasts:
    origins: np.ndarray  # row positions of forecast origins
    dist: LocationScale  # arrays shaped (n_origins, n_assets)
    model: str


def constant_gaussian(y: np.ndarray, origins: np.ndarray, h: int, min_obs: int) -> Forecasts:
    mu, sd = expanding_mean_std(y, origins, h, min_obs)
    return Forecasts(origins, LocationScale(mu, sd, None), "const_gaussian")


def ewma_student_t(
    log_ret: np.ndarray,
    y: np.ndarray,
    origins: np.ndarray,
    h: int,
    min_obs: int,
    lam: float,
    df: float,
    mean: np.ndarray | None = None,
) -> Forecasts:
    """Student-t with variance h·σ²_EWMA (scale = sd·sqrt((ν−2)/ν)); location = expanding mean."""
    var = ewma_variance(log_ret, lam)
    mu, _ = expanding_mean_std(y, origins, h, min_obs)
    if mean is not None:
        mu = mean
    sd = np.sqrt(h * var[origins])
    scale = sd * np.sqrt((df - 2.0) / df)
    return Forecasts(origins, LocationScale(mu, scale, df), "ewma_t")
