"""Helpers shared by experiment analyses."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import BacktestConfig, BacktestResult, MarketData, Strategy, run_backtest
from axiom.backtest.metrics import performance, sessions_per_year
from axiom.risk.engine import RiskLimits
from axiom.stats.bootstrap import bootstrap_mean_test


def make_config(spec: dict, cost: CostModel, limits: RiskLimits) -> BacktestConfig:
    ex = spec["execution"]
    return BacktestConfig(
        cost_model=cost,
        execution_lag=int(ex["execution_lag_sessions"]),
        schedule=ex["schedule"],
        first_decision=pd.Timestamp(ex["first_decision"]),
        risk_limits=limits,
    )


def run(
    strategy: Strategy, data: MarketData, spec: dict, cost: CostModel, limits: RiskLimits
) -> BacktestResult:
    return run_backtest(strategy, data, make_config(spec, cost, limits))


def run_from_period_start(
    strategy: Strategy,
    data: MarketData,
    spec: dict,
    cost: CostModel,
    limits: RiskLimits,
    period: list[str],
    warmup_months: int = 15,
) -> BacktestResult:
    """Run so that wealth is ~1.0 (= notional capital) when ``period`` starts.

    Needed for fixed (per-trade) fees, whose relative size depends on wealth (audit finding).
    The first decision is the last month-end before the period; data start ``warmup_months``
    earlier so look-back signals are available.
    """
    start = pd.Timestamp(period[0])
    sliced = data.slice(start - pd.DateOffset(months=warmup_months), None)
    s2 = {
        **spec,
        "execution": {
            **spec["execution"],
            "first_decision": str((start - pd.DateOffset(months=1)).date()),
        },
    }
    return run(strategy, sliced, s2, cost, limits)


def count_threshold_pass(n_pass: int, n_total: int, rule: dict) -> bool:
    """Integer-count criterion ``{min_count: k, of: n}`` (avoids 2/3 vs 0.6667 rounding traps)."""
    if int(rule["of"]) != n_total:
        raise ValueError(f"criterion expects {rule['of']} items, analysis produced {n_total}")
    return n_pass >= int(rule["min_count"])


def period_slice(s: pd.Series | pd.DataFrame, period: list[str]) -> Any:
    return s.loc[period[0] : period[1]]


def period_metrics(
    res: BacktestResult, cash: pd.Series, period: list[str], bench: BacktestResult | None
) -> dict:
    r = period_slice(res.returns, period)
    b = period_slice(bench.returns, period) if bench is not None else None
    exposure = 1.0 - res.cash_weight
    return performance(
        r,
        period_slice(cash, period),
        benchmark=b,
        turnover=res.turnover,
        cost_fraction=res.cost_fraction,
        exposure=exposure,
    )


def active_log_growth(a: BacktestResult, b: BacktestResult, period: list[str]) -> float:
    ra, rb = period_slice(a.returns, period), period_slice(b.returns, period)
    d = np.log1p(ra) - np.log1p(rb)
    return float(d.mean() * sessions_per_year(ra.index))


def active_bootstrap(a: BacktestResult, b: BacktestResult, period: list[str], boot: dict) -> dict:
    ra, rb = period_slice(a.returns, period), period_slice(b.returns, period)
    d = (np.log1p(ra) - np.log1p(rb)).to_numpy()
    spy = sessions_per_year(ra.index)
    t = bootstrap_mean_test(
        d,
        mean_block=float(boot["mean_block_sessions"]),
        n_boot=int(boot["n_boot"]),
        seed=int(boot["seed"]),
    )
    return {
        "ann_active_log_growth": t.estimate * spy,
        "p_one_sided": t.p_value_one_sided,
        "ci95_low_ann": t.ci_low * spy,
        "ci95_high_ann": t.ci_high * spy,
        "n": t.n,
        "n_boot": t.n_boot,
        "mean_block": t.mean_block,
    }


def fmt_pct(x: float | None, d: int = 2) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "n/a"
    return f"{x * 100:.{d}f}%"


def fmt_num(x: float | None, d: int = 3) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "n/a"
    return f"{x:.{d}f}"
