"""Reference-portfolio backtest on the SYNTHETIC fixture (behaviour check, not evidence).

Runs the existing causal backtest engine (``axiom.backtest.engine``: next-session execution,
truncated history views, independent risk check) over CAD total returns built from the fixture's
closes and USDCAD rate. Baselines: cash, buy-and-hold 50/50, month-end equal weight, and a
20-session momentum top-1. The fixture prices are hand-designed paths, so these numbers verify
plumbing and causality only; they carry no information about real markets.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import BacktestConfig, HistoryView, MarketData, Strategy, run_backtest
from axiom.execution.fixtures import ET, FIXTURE_ID, MarketStream
from axiom.portfolio.rules import BuyAndHold, CashOnly, EqualWeight, top_k_equal_weight
from axiom.risk.engine import RiskLimits

ONE_WAY_BPS = 10.0  # flat stand-in for spread + slippage + FX (stated assumption, not calibrated)


def fixture_market_data(market: MarketStream) -> MarketData:
    """CAD simple returns per session; NaN where an instrument has no bar (no forward fill)."""
    days = market.session_dates
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="date")
    fx = {
        datetime.fromisoformat(r.observed_at).astimezone(ET).date(): float(r.rate)
        for r in market.fx
    }
    cols: dict[str, list[float]] = {}
    for iid, ins in sorted(market.instruments.items()):
        bars = {b.session_date: b for b in market.bars.get(iid, [])}
        if not bars:
            continue  # instrument with no observations cannot be held (reported as unavailable)
        conv = (lambda d: fx[d]) if ins.currency.value != "CAD" else (lambda d: 1.0)
        cols[iid] = [float(bars[d].close) * conv(d) if d in bars else np.nan for d in days]
    px = pd.DataFrame(cols, index=idx)
    rets = px / px.shift(1) - 1.0
    rets.iloc[0] = np.nan
    return MarketData(rets.iloc[1:], pd.Series(0.0, index=idx[1:]))


class SessionMomentum(Strategy):
    """Top-k by trailing ``window``-session log return among instruments fresh at the decision."""

    def __init__(self, window: int = 20, top_k: int = 1, name: str | None = None) -> None:
        self.window = window
        self.top_k = top_k
        self.name = name or f"momentum_{window}s_top{top_k}"

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        lr = view.log_returns
        if lr.shape[0] < self.window:
            return None
        sig = lr[-self.window :].sum(axis=0)  # NaN anywhere in the window -> NaN -> ineligible
        return top_k_equal_weight(sig, view.fresh_mask(), self.top_k)


def run_fixture_backtest(fixture_dir: Path) -> dict[str, Any]:
    market = MarketStream(fixture_dir)
    data = fixture_market_data(market)
    core = ["syn:alpha", "syn:ca-broad", "syn:gamma", "syn:us-broad"]
    strategies: list[Strategy] = [
        CashOnly(),
        BuyAndHold({"syn:us-broad": 0.5, "syn:ca-broad": 0.5}, name="buy_hold_50_50"),
        EqualWeight(universe=core, name="equal_weight_core"),
        SessionMomentum(20, 1),
    ]
    limits = RiskLimits(
        version="fixture-v1",
        mode="paper",
        long_only=True,
        max_gross_exposure=1.0,
        max_position_weight=1.0,
        max_positions=4,
        weight_tolerance=1e-9,
    )
    cfg = BacktestConfig(
        cost_model=CostModel.flat(ONE_WAY_BPS), schedule="month_end", risk_limits=limits
    )
    out: dict[str, Any] = {
        "fixture_id": FIXTURE_ID,
        "evidence": "SYNTHETIC: behaviour check only; not empirical performance evidence",
        "instruments": data.instruments,
        "sessions": [str(data.dates[0].date()), str(data.dates[-1].date()), len(data.dates)],
        "one_way_cost_bps": ONE_WAY_BPS,
        "risk_limits": limits.model_dump(),
        "results": [],
    }
    for s in strategies:
        try:
            res = run_backtest(s, data, cfg)
        except Exception as e:  # fail closed and report, e.g. DataGapError on a held gap
            out["results"].append(
                {"strategy": s.name, "status": f"BLOCKED: {type(e).__name__}: {e}"}
            )
            continue
        held = res.weights.iloc[-1]
        trades = res.trade_log
        out["results"].append(
            {
                "strategy": s.name,
                "status": "OK",
                "final_wealth": round(float(res.wealth.iloc[-1]), 6),
                "total_return": round(float(res.wealth.iloc[-1] - 1.0), 6),
                "max_drawdown": round(float((res.wealth / res.wealth.cummax() - 1.0).min()), 6),
                "turnover": round(float(res.turnover.sum()), 6),
                "costs": round(float(res.cost_fraction.sum()), 6),
                "n_trades": len(trades),
                "decisions": [
                    {
                        "decision": str(r["decision_date"].date()),
                        "execution": str(r["execution_date"].date())
                        if pd.notna(r["execution_date"])
                        else None,
                        "risk": r["risk_decision"],
                    }
                    for _, r in res.decision_log.iterrows()
                ],
                "final_weights": {k: round(float(v), 6) for k, v in held.items() if abs(v) > 1e-12},
            }
        )
    return out


def render(out: dict[str, Any]) -> str:
    s0, s1, n = out["sessions"]
    lines = [
        f"Fixture backtest ({out['fixture_id']}; {out['evidence']})",
        f"  {n} return sessions {s0}..{s1}; flat one-way cost {out['one_way_cost_bps']} bps; "
        "month-end decisions, next-session execution",
        "",
        f"  {'strategy':<22}{'final':>10}{'total':>10}{'maxDD':>10}{'turnover':>10}{'costs':>10}  trades",
    ]
    for r in out["results"]:
        if r["status"] != "OK":
            lines.append(f"  {r['strategy']:<22}{r['status']}")
            continue
        lines.append(
            f"  {r['strategy']:<22}{r['final_wealth']:>10.4f}{r['total_return']:>10.2%}"
            f"{r['max_drawdown']:>10.2%}{r['turnover']:>10.3f}{r['costs']:>10.4%}  {r['n_trades']}"
        )
        for d in r["decisions"]:
            lines.append(
                f"      decided {d['decision']} -> executes {d['execution']}  risk={d['risk']}"
            )
        lines.append(f"      final weights {r['final_weights']}")
    return "\n".join(lines)
