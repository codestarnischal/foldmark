"""Performance metrics. Annualisation uses the observed number of sessions per year."""

from __future__ import annotations

import numpy as np
import pandas as pd

from axiom.stats.inference import ols_alpha_beta


def sessions_per_year(index: pd.DatetimeIndex) -> float:
    """Observed sessions per calendar year: (n - 1) intervals over the elapsed time."""
    years = (index[-1] - index[0]).days / 365.25
    return (len(index) - 1) / years if years > 0 else float("nan")


def period_years(index: pd.DatetimeIndex) -> float:
    """Elapsed years covered by n daily returns (each return spans one session interval)."""
    return len(index) / sessions_per_year(index)


def max_drawdown(wealth: pd.Series) -> tuple[float, pd.Timestamp | None, pd.Timestamp | None, int]:
    """(max drawdown as a negative fraction, peak date, trough date, longest underwater sessions).

    ``wealth`` is end-of-session wealth for a slice starting from wealth 1.0 *before* its first
    session, so a loss on the first session counts (audit finding). The peak date is None when
    the peak is the slice's starting point.
    """
    w = np.r_[1.0, wealth.to_numpy(dtype=float)]
    peak = np.maximum.accumulate(w)
    dd = w / peak - 1.0
    i = int(np.argmin(dd))
    j = int(np.argmax(w[: i + 1]))
    under = dd[1:] < 0
    longest = run = 0
    for u in under:
        run = run + 1 if u else 0
        longest = max(longest, run)
    peak_date = wealth.index[j - 1] if j > 0 else None
    trough_date = wealth.index[i - 1] if i > 0 else None
    return float(dd[i]), peak_date, trough_date, longest


def to_monthly(returns: pd.Series) -> pd.Series:
    di = pd.DatetimeIndex(returns.index)
    g = (1.0 + returns).groupby([di.year, di.month]).prod() - 1.0
    g.index = pd.DatetimeIndex(
        [pd.Timestamp(year=y, month=m, day=1) + pd.offsets.MonthEnd(0) for y, m in g.index]
    )
    return g


def performance(
    returns: pd.Series,
    cash: pd.Series,
    *,
    benchmark: pd.Series | None = None,
    turnover: pd.Series | None = None,
    cost_fraction: pd.Series | None = None,
    exposure: pd.Series | None = None,
) -> dict[str, float | str | None]:
    """Metrics for a daily simple-return series over its own index (period slice)."""
    r = returns.astype(float)
    rf = cash.reindex(r.index).astype(float)
    idx = pd.DatetimeIndex(r.index)
    spy = sessions_per_year(idx)
    years = period_years(idx)
    wealth = (1.0 + r).cumprod()
    total = float(wealth.iloc[-1] - 1.0)
    cagr = float(wealth.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 else float("nan")
    lr = np.log1p(r)
    ex = r - rf
    vol = float(r.std(ddof=1) * np.sqrt(spy))
    ex_sd = float(ex.std(ddof=1))
    sharpe = float(ex.mean() / ex_sd * np.sqrt(spy)) if ex_sd > 0 else float("nan")
    downside = float(np.sqrt(np.mean(np.minimum(ex, 0.0) ** 2)) * np.sqrt(spy))
    sortino = float(ex.mean() * spy / downside) if downside > 0 else float("nan")
    mdd, peak, trough, under = max_drawdown(wealth)
    q = np.quantile(r, 0.05)
    cvar95_d = float(r[r <= q].mean())
    m = to_monthly(r)
    qm = np.quantile(m, 0.05)
    out: dict[str, float | str | None] = {
        "start": str(r.index[0].date()),
        "end": str(r.index[-1].date()),
        "n_sessions": len(r),
        "years": years,
        "sessions_per_year": spy,
        "total_return": total,
        "cagr": cagr,
        "ann_log_growth": float(lr.mean() * spy),
        "ann_vol": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": mdd,
        "mdd_peak": str(peak.date()) if peak is not None else None,
        "mdd_trough": str(trough.date()) if trough is not None else None,
        "longest_underwater_sessions": under,
        "calmar": float(cagr / abs(mdd)) if mdd < 0 else float("nan"),
        "cvar95_daily": cvar95_d,
        "cvar95_monthly": float(m[m <= qm].mean()),
        "worst_month": float(m.min()),
        "best_month": float(m.max()),
    }
    if turnover is not None:
        out["turnover_ann"] = float(turnover.reindex(r.index).sum() / years)
    if cost_fraction is not None:
        out["cost_drag_ann"] = float(cost_fraction.reindex(r.index).sum() / years)
    if exposure is not None:
        out["avg_exposure"] = float(exposure.reindex(r.index).mean())
    if benchmark is not None:
        b = benchmark.reindex(r.index).astype(float)
        active = r - b
        te = float(active.std(ddof=1) * np.sqrt(spy))
        out["active_ann_log_growth"] = float((np.log1p(r) - np.log1p(b)).mean() * spy)
        out["tracking_error"] = te
        out["information_ratio"] = float(active.mean() * spy / te) if te > 0 else float("nan")
        mb = to_monthly(b)
        mrf = to_monthly(rf)
        reg = ols_alpha_beta((m - mrf).to_numpy(), (mb - mrf).to_numpy(), hac_lags=3)
        out["alpha_ann_monthly_ols"] = reg["alpha"] * 12
        out["alpha_t_nw3"] = reg["alpha_t"]
        out["beta"] = reg["beta"]
        out["monthly_hit_rate_vs_bench"] = float((m > mb.reindex(m.index)).mean())
    return out
