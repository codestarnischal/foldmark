"""Point-in-time return features.

All functions take arrays that end at the decision session (inclusive) and never look
past the last row. Conventions:

* ``log_ret[t] = log(1 + r[t])`` where ``r[t]`` is the simple total return from close t-1 to
  close t.
* ``trailing_return(log_ret, month_end_pos, L, skip)`` at decision month m (whose month-end
  session is ``month_end_pos[-1]``) compounds returns over months (m-skip-L, m-skip], i.e.
  from the close of month-end m-skip-L to the close of month-end m-skip.
"""

from __future__ import annotations

import numpy as np


def log_returns(simple: np.ndarray) -> np.ndarray:
    simple = np.asarray(simple, dtype=float)
    if np.any(simple[np.isfinite(simple)] <= -1.0):
        raise ValueError("simple return <= -100% cannot be log-transformed")
    return np.log1p(simple)


def cumulative_log(log_ret: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (cumulative log return with NaN treated as 0, cumulative NaN count).

    Both have a leading zero row so that sums over rows (a, b] are ``c[b+1] - c[a+1]``.
    """
    lr = np.asarray(log_ret, dtype=float)
    nan = np.isnan(lr)
    c = np.vstack([np.zeros((1, *lr.shape[1:])), np.cumsum(np.where(nan, 0.0, lr), axis=0)])
    n = np.vstack([np.zeros((1, *lr.shape[1:])), np.cumsum(nan, axis=0)])
    return c, n


def window_log_return(c: np.ndarray, n: np.ndarray, start_pos: int, end_pos: int) -> np.ndarray:
    """Sum of log returns over rows (start_pos, end_pos]; NaN if any row in the window is NaN."""
    if not (start_pos < end_pos):
        raise ValueError("window must be non-empty: start_pos < end_pos")
    s = c[end_pos + 1] - c[start_pos + 1]
    bad = (n[end_pos + 1] - n[start_pos + 1]) > 0
    return np.where(bad, np.nan, s)


def trailing_return(
    log_ret: np.ndarray, month_end_pos: np.ndarray, lookback_months: int, skip_months: int = 0
) -> np.ndarray:
    """Compounded simple return over the L months ending ``skip`` months before the decision.

    ``month_end_pos`` must be the positions (into ``log_ret`` rows) of month-end sessions up to
    and including the decision session (the last element). Returns NaN when history is short.
    """
    me = np.asarray(month_end_pos, dtype=int)
    if lookback_months < 1 or skip_months < 0:
        raise ValueError("lookback_months >= 1 and skip_months >= 0 required")
    if me[-1] != len(log_ret) - 1:
        raise ValueError("decision must be the last row of the history passed in")
    k_end = len(me) - 1 - skip_months
    k_start = k_end - lookback_months
    width = np.asarray(log_ret).shape[1:] or (1,)
    if k_start < 0:
        return np.full(width, np.nan)
    c, n = cumulative_log(log_ret)
    return np.expm1(window_log_return(c, n, int(me[k_start]), int(me[k_end])))


def realized_volatility(log_ret: np.ndarray, window: int) -> np.ndarray:
    """Sample std of the last ``window`` log returns (NaN if insufficient / missing)."""
    lr = np.asarray(log_ret, dtype=float)
    if len(lr) < window:
        return np.full(lr.shape[1:], np.nan)
    tail = lr[-window:]
    out = np.nanstd(tail, axis=0, ddof=1)
    out[np.isnan(tail).any(axis=0)] = np.nan
    return out
