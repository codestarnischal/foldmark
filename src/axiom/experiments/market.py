"""Assemble research MarketData and reporting FX from ingested panels."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from axiom.backtest.engine import MarketData
from axiom.data.calendar import month_end_sessions
from axiom.data.datasets import Panel, load_panel

MARKET_ID = "ff.mkt.vw"
RF_ID = "ff.factor.rf"


@dataclass(frozen=True)
class ResearchData:
    market: MarketData
    universe: list[str]
    provenance: dict[str, dict[str, str]]


def daily_cash_from_monthly(sessions: pd.DatetimeIndex, rf_monthly: pd.Series) -> pd.Series:
    """Spread each month's T-bill return geometrically over that month's sessions.

    rf_d = (1 + RF_m)^(1/n_m) − 1 for the n_m sessions of month m. The 1-month bill return is
    known at the start of the month (bill bought at the prior month end), so this is causal.
    Fails closed if any month lacks an RF value or the sample ends mid-month.
    """
    sessions = pd.DatetimeIndex(sessions)
    if len(month_end_sessions(sessions)) == 0 or month_end_sessions(sessions)[-1] != sessions[-1]:
        raise ValueError("sample ends mid-month: cannot spread monthly RF without the full month")
    key = sessions.to_period("M")
    rf_m = pd.Series(rf_monthly.to_numpy(), index=pd.DatetimeIndex(rf_monthly.index).to_period("M"))
    per_session = rf_m.reindex(key)
    if per_session.isna().any():
        raise ValueError("monthly RF missing for some session months; fail closed")
    n = pd.Series(1, index=sessions).groupby(key).transform("size").to_numpy()
    out = (1.0 + per_session.to_numpy()) ** (1.0 / n) - 1.0
    return pd.Series(out, index=sessions, name="cash")


def build_research_data(
    returns_dataset: str,
    factors_dataset: str,
    include_universe: bool = True,
    cash_rf_monthly_dataset: str | None = None,
) -> ResearchData:
    ret: Panel = load_panel(returns_dataset)
    fac: Panel = load_panel(factors_dataset)
    if not ret.data.index.equals(fac.data.index):
        raise ValueError("returns and factors datasets have different session calendars")
    f = fac.data
    panels = [ret, fac]
    if cash_rf_monthly_dataset:
        mon = load_panel(cash_rf_monthly_dataset)
        panels.append(mon)
        cash = daily_cash_from_monthly(pd.DatetimeIndex(ret.data.index), mon.data[RF_ID])
        cash_note = f"{cash_rf_monthly_dataset} RF spread geometrically over each month's sessions"
    else:
        cash = f[RF_ID].rename("cash")
        cash_note = f"{factors_dataset} daily RF (rounded to 0.01%/day)"
    # Market total return: excess return plus the (more precise) cash return.
    mkt = (f["ff.factor.mkt_rf"] + cash).rename(MARKET_ID)
    cols = [*list(ret.data.columns), MARKET_ID] if include_universe else [MARKET_ID]
    frame = pd.concat([ret.data, mkt], axis=1)[cols]
    md = MarketData(frame, cash)
    prov: dict[str, dict[str, str]] = {
        p.dataset: {"snapshot_id": p.snapshot_id, "dataset_version": p.dataset_version}
        for p in panels
    }
    prov["derived"] = {MARKET_ID: "ff.factor.mkt_rf + cash", "cash": cash_note}
    universe = list(ret.data.columns) if include_universe else []
    return ResearchData(md, universe, prov)


@dataclass(frozen=True)
class ReportingFX:
    rate: pd.Series  # CAD per USD aligned to sessions (forward-filled within limit)
    n_forward_filled: int
    snapshot_id: str


def reporting_fx(dataset: str, sessions: pd.DatetimeIndex, max_ffill: int) -> ReportingFX:
    p = load_panel(dataset)
    s = p.data.iloc[:, 0]
    aligned = s.reindex(sessions)
    filled = aligned.ffill(limit=max_ffill)
    n_ff = int(aligned.isna().sum() - filled.isna().sum())
    return ReportingFX(filled, n_ff, p.snapshot_id)


def to_cad(returns_usd: pd.Series, fx: pd.Series) -> pd.Series:
    """CAD return of a USD-denominated portfolio held in a USD account: (1+r)·FX_t/FX_{t-1} − 1."""
    f = fx.reindex(returns_usd.index)
    if f.isna().any():
        missing = f.index[f.isna()]
        raise ValueError(
            f"FX missing for {len(missing)} sessions, e.g. {list(missing[:3])}; fail closed"
        )
    ratio = f / f.shift(1)
    out = (1.0 + returns_usd) * ratio - 1.0
    return out.iloc[1:]


def realized_holding_returns(
    log_returns: np.ndarray, starts: np.ndarray, ends: np.ndarray
) -> np.ndarray:
    """Compounded simple returns over rows (start, end] for each pair (NaN if any NaN)."""
    c = np.vstack([np.zeros((1, log_returns.shape[1])), np.nancumsum(log_returns, axis=0)])
    n = np.vstack([np.zeros((1, log_returns.shape[1])), np.cumsum(np.isnan(log_returns), axis=0)])
    s = c[ends + 1] - c[starts + 1]
    bad = (n[ends + 1] - n[starts + 1]) > 0
    return np.where(bad, np.nan, np.expm1(s))
