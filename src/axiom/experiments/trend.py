"""EXP-0002-style analysis: absolute-momentum trend filter vs buy-and-hold (risk overlay)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from axiom.backtest.costs import CostModel
from axiom.backtest.metrics import performance
from axiom.experiments.common import (
    active_bootstrap,
    active_log_growth,
    count_threshold_pass,
    period_metrics,
    period_slice,
    run,
)
from axiom.experiments.market import MARKET_ID, ReportingFX, ResearchData, to_cad
from axiom.portfolio.rules import BuyAndHold, CashOnly, TrendFilter
from axiom.risk.engine import RiskLimits


def analyze(
    spec: dict,
    rd: ResearchData,
    limits: RiskLimits,
    fx: ReportingFX | None,
    n_boot_override: int | None = None,
) -> dict[str, Any]:
    data = rd.market
    cash = data.cash_returns
    periods = spec["periods"]
    pre, post = periods["pre_publication"], periods["post_publication"]
    boot = dict(spec["statistics"]["bootstrap"])
    if n_boot_override:
        boot["n_boot"] = n_boot_override
    base = CostModel.from_config(spec["costs"])

    mkt = run(BuyAndHold({MARKET_ID: 1.0}, name="market_vw_buy_and_hold"), data, spec, base, limits)
    cashr = run(CashOnly(), data, spec, base, limits)
    configs = [("primary", spec["primary"]["lookback_months"])] + [
        (f"trend_L{c['lookback_months']}", c["lookback_months"]) for c in spec["sensitivity_family"]
    ]
    res = {
        label: run(TrendFilter(MARKET_ID, L, name=label), data, spec, base, limits)
        for label, L in configs
    }
    primary = res["primary"]

    out: dict[str, Any] = {"periods": periods, "metrics": {}, "family": {}, "tests": {}}
    for pname, per in [("pre_publication", pre), ("post_publication", post)]:
        out["metrics"][pname] = {
            "primary": period_metrics(primary, cash, per, mkt),
            "market_vw_buy_and_hold": period_metrics(mkt, cash, per, None),
            "cash": period_metrics(cashr, cash, per, None),
        }
    for label, _L in configs:
        r = res[label]
        m_post = period_metrics(r, cash, post, mkt)
        m_pre = period_metrics(r, cash, pre, mkt)
        mk_post = out["metrics"]["post_publication"]["market_vw_buy_and_hold"]
        mk_pre = out["metrics"]["pre_publication"]["market_vw_buy_and_hold"]
        dl = r.decision_log
        w = dl[f"w:{MARKET_ID}"].to_numpy() if not dl.empty else np.array([])
        out["family"][label] = {
            "post_pub_mdd_ratio": abs(m_post["max_drawdown"]) / abs(mk_post["max_drawdown"]),
            "pre_pub_mdd_ratio": abs(m_pre["max_drawdown"]) / abs(mk_pre["max_drawdown"]),
            "post_pub_active_log_growth": active_log_growth(r, mkt, post),
            "pre_pub_active_log_growth": active_log_growth(r, mkt, pre),
            "post_pub_sharpe": m_post["sharpe"],
            "post_pub_avg_exposure": m_post.get("avg_exposure"),
            "n_switches_total": int(np.sum(np.abs(np.diff(w)) > 0.5)) if len(w) > 1 else 0,
        }
    out["tests"]["post_pub_active_bootstrap"] = active_bootstrap(primary, mkt, post, boot)
    out["tests"]["pre_pub_active_bootstrap"] = active_bootstrap(primary, mkt, pre, boot)

    stress = {}
    for mult in spec["costs"]["stress_multipliers"]:
        p_ = run(
            TrendFilter(MARKET_ID, spec["primary"]["lookback_months"]),
            data,
            spec,
            base.scaled(mult),
            limits,
        )
        stress[f"x{mult}"] = {
            "post_pub_active": active_log_growth(p_, mkt, post),
            "pre_pub_active": active_log_growth(p_, mkt, pre),
        }
    stress["x1.0"] = {
        "post_pub_active": active_log_growth(primary, mkt, post),
        "pre_pub_active": active_log_growth(primary, mkt, pre),
    }
    out["cost_stress"] = stress

    if fx is not None:
        per = periods["cad_reporting"]
        cad = {}
        for name, r in [
            ("primary", primary),
            ("market_vw_buy_and_hold", mkt),
            ("cash_usd_tbills", cashr),
        ]:
            x = to_cad(
                period_slice(
                    r.returns, [str(pd.Timestamp(per[0]) - pd.Timedelta(days=10)), per[1]]
                ),
                fx.rate,
            )
            x = period_slice(x, per)
            cad[name] = performance(x, pd.Series(0.0, index=x.index))
        out["cad_reporting"] = {
            "metrics": cad,
            "fx_forward_filled_sessions": fx.n_forward_filled,
            "fx_snapshot": fx.snapshot_id,
            "note": "Sharpe/Sortino here use a zero risk-free rate (no CAD T-bill series ingested yet).",
        }

    ac = spec["acceptance_criteria"]
    fp = out["family"]["primary"]
    mpost = out["metrics"]["post_publication"]
    sens = [v for k, v in out["family"].items() if k != "primary"]
    n_b1 = int(sum(v["post_pub_mdd_ratio"] <= ac["B1_post_pub_mdd_ratio_at_most"] for v in sens))
    b5_rule = ac["B5_sensitivity_variants_meeting_B1"]
    if ac["B2_lower_bound"] != "percentile_2.5_of_bootstrap_mean":
        raise ValueError("unsupported B2_lower_bound definition")
    lower = out["tests"]["post_pub_active_bootstrap"]["ci95_low_ann"]
    crit = {
        "B1": {
            "value": fp["post_pub_mdd_ratio"],
            "threshold": f"<= {ac['B1_post_pub_mdd_ratio_at_most']}",
            "pass": fp["post_pub_mdd_ratio"] <= ac["B1_post_pub_mdd_ratio_at_most"],
        },
        "B2": {
            "value": lower,
            "threshold": f"> {ac['B2_post_pub_log_growth_noninferiority_margin']}",
            "pass": lower > ac["B2_post_pub_log_growth_noninferiority_margin"],
        },
        "B3": {
            "value": mpost["primary"]["sharpe"] - mpost["market_vw_buy_and_hold"]["sharpe"],
            "threshold": ">= 0",
            "pass": mpost["primary"]["sharpe"] >= mpost["market_vw_buy_and_hold"]["sharpe"],
        },
        "B4": {
            "value": fp["pre_pub_mdd_ratio"],
            "threshold": f"<= {ac['B4_pre_pub_mdd_ratio_at_most']}",
            "pass": fp["pre_pub_mdd_ratio"] <= ac["B4_pre_pub_mdd_ratio_at_most"],
        },
        "B5": {
            "value": f"{n_b1} of {len(sens)}",
            "threshold": f">= {b5_rule['min_count']} of {b5_rule['of']}",
            "pass": count_threshold_pass(n_b1, len(sens), b5_rule),
        },
    }
    for v in crit.values():
        v["pass"] = bool(v["pass"])
    out["criteria"] = crit
    out["decision"] = decide({k: v["pass"] for k, v in crit.items()})
    out["_series"] = {
        "primary": primary,
        "market_vw_buy_and_hold": mkt,
        "cash": cashr,
        **{f"family:{k}": v for k, v in res.items() if k != "primary"},
    }
    return out


def decide(c: dict[str, bool]) -> str:
    """Decision rule, transcribed literally from the EXP-0002 preregistration text."""
    if all(c[k] for k in ("B1", "B2", "B3", "B4", "B5")):
        return "candidate risk overlay for paper"
    if c["B1"] and c["B4"] and (not c["B2"] or not c["B3"]):
        return "retain for research"
    return "reject"
