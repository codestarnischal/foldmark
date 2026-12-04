"""EXP-0001-style analysis: cross-sectional momentum vs equal weight (preregistered criteria)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from axiom.backtest.costs import CostModel
from axiom.backtest.engine import HistoryView
from axiom.backtest.metrics import performance
from axiom.data.calendar import month_end_sessions
from axiom.experiments.common import (
    active_bootstrap,
    active_log_growth,
    count_threshold_pass,
    period_metrics,
    period_slice,
    run,
    run_from_period_start,
)
from axiom.experiments.market import (
    MARKET_ID,
    ReportingFX,
    ResearchData,
    realized_holding_returns,
    to_cad,
)
from axiom.portfolio.rules import (
    BuyAndHold,
    CashOnly,
    CrossSectionalMomentum,
    EqualWeight,
    HistoricalMeanRanking,
)
from axiom.risk.engine import RiskLimits
from axiom.stats.inference import holm_adjust, newey_west_tstat, spearman
from axiom.stats.sharpe import deflated_sharpe_ratio, sharpe


def _family(spec: dict, universe: list[str]) -> list[tuple[str, Any, bool]]:
    """(label, strategy, is_momentum) for primary + sensitivity + naive baseline."""
    p = spec["primary"]
    out: list[tuple[str, Any, bool]] = [
        (
            "primary",
            CrossSectionalMomentum(
                p["lookback_months"], p["skip_months"], p["top_k"], universe=universe
            ),
            True,
        )
    ]
    for c in spec["sensitivity_family"]:
        s = CrossSectionalMomentum(
            c["lookback_months"], c["skip_months"], c["top_k"], universe=universe
        )
        out.append((s.name, s, True))
    nb = spec["naive_signal_baseline"]
    hm = HistoricalMeanRanking(nb["top_k"], nb["min_months"], universe=universe)
    out.append((hm.name, hm, False))
    return out


def information_coefficients(
    strategy: Any, rd: ResearchData, lag: int, periods: dict, nw_lags: int = 3
) -> dict:
    """Monthly Spearman IC: signal at decision d vs return from execution(d) to execution(d+1)."""
    data = rd.market
    dates = data.dates
    R = data.returns.to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        LR = np.log1p(R)
    me = np.searchsorted(dates, month_end_sessions(dates))
    cols = np.array([data.instruments.index(u) for u in rd.universe])
    rows = []
    for k in range(len(me) - 1):
        d = me[k]
        e0, e1 = d + lag, me[k + 1] + lag
        if e1 >= len(dates):
            break
        view = HistoryView(data, int(d), me, LR)
        sig = strategy.signal(view)[cols]
        real = realized_holding_returns(LR[:, cols], np.array([e0]), np.array([e1]))[0]
        rows.append((dates[d], spearman(sig, real)))
    ic = pd.Series(dict(rows)).dropna()
    out = {}
    for name, per in periods.items():
        x = period_slice(ic, per).to_numpy()
        m, _se, t = newey_west_tstat(x, nw_lags)
        out[name] = {
            "mean_ic": m,
            "nw_t": t,
            "n_months": len(x),
            "share_positive": float((x > 0).mean()),
        }
    return out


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
    base_cost = CostModel.from_config(spec["costs"])
    uni = rd.universe

    fam = _family(spec, uni)
    ew = run(EqualWeight(uni, name="equal_weight_12"), data, spec, base_cost, limits)
    mkt = run(
        BuyAndHold({MARKET_ID: 1.0}, name="market_vw_buy_and_hold"), data, spec, base_cost, limits
    )
    cashr = run(CashOnly(), data, spec, base_cost, limits)
    results = {label: run(s, data, spec, base_cost, limits) for label, s, _ in fam}
    primary = results["primary"]

    out: dict[str, Any] = {"periods": periods, "metrics": {}, "family": {}, "tests": {}}
    for pname, per in [("pre_publication", pre), ("post_publication", post)]:
        out["metrics"][pname] = {
            "primary": period_metrics(primary, cash, per, ew),
            "equal_weight_12": period_metrics(ew, cash, per, None),
            "market_vw_buy_and_hold": period_metrics(mkt, cash, per, None),
            "cash": period_metrics(cashr, cash, per, None),
        }

    # Family: post-pub tests vs EW (paired: same bootstrap seed/indices), Holm adjustment.
    pvals, labels, active_srs = [], [], []
    for label, _s, is_mom in fam:
        res = results[label]
        t_post = active_bootstrap(res, ew, post, boot)
        a = period_slice(res.returns - ew.returns, post)
        active_srs.append(sharpe(a.to_numpy()))
        out["family"][label] = {
            "is_momentum": is_mom,
            "post_pub": t_post,
            "pre_pub_active_log_growth": active_log_growth(res, ew, pre),
            "post_pub_metrics": period_metrics(res, cash, post, ew),
        }
        pvals.append(t_post["p_one_sided"])
        labels.append(label)
    for label, padj in zip(labels, holm_adjust(pvals), strict=True):
        out["family"][label]["post_pub"]["p_holm"] = padj

    # Primary tests.
    out["tests"]["T1_post_pub"] = out["family"]["primary"]["post_pub"]
    out["tests"]["T2_pre_pub"] = active_bootstrap(primary, ew, pre, boot)
    active_post = period_slice(primary.returns - ew.returns, post).to_numpy()
    out["tests"]["T3_dsr"] = deflated_sharpe_ratio(
        active_post, n_trials=len(fam), var_trials_sr=float(np.var(active_srs, ddof=1))
    )
    out["tests"]["ic"] = information_coefficients(
        fam[0][1],
        rd,
        int(spec["execution"]["execution_lag_sessions"]),
        {"pre_publication": pre, "post_publication": post},
        nw_lags=int(spec["statistics"]["ic_newey_west_lags"]),
    )

    # Cost stress (multipliers on the schedule) and fixed-fee stress.
    stress = {}
    for mult in spec["costs"]["stress_multipliers"]:
        c = base_cost.scaled(mult)
        p_ = run(_family(spec, uni)[0][1], data, spec, c, limits)
        e_ = run(EqualWeight(uni), data, spec, c, limits)
        stress[f"x{mult}"] = {
            "post_pub_active": active_log_growth(p_, e_, post),
            "pre_pub_active": active_log_growth(p_, e_, pre),
        }
    stress["x1.0"] = {
        "post_pub_active": active_log_growth(primary, ew, post),
        "pre_pub_active": active_log_growth(primary, ew, pre),
    }
    ff = spec["costs"].get("fixed_fee_stress")
    if ff:
        # Each period restarts at wealth 1.0 = notional capital so the fee's relative size is
        # right at the period start (it still shrinks as the account grows, as it would).
        c = CostModel(
            schedule=base_cost.schedule,
            fixed_fee=float(ff["fixed_fee"]),
            notional_capital=float(ff["notional_capital"]),
        )
        row: dict[str, Any] = {**ff}
        for key, per in (("post_pub_active", post), ("pre_pub_active", pre)):
            p_ = run_from_period_start(_family(spec, uni)[0][1], data, spec, c, limits, per)
            e_ = run_from_period_start(EqualWeight(uni), data, spec, c, limits, per)
            row[key] = active_log_growth(p_, e_, per)
        stress["fixed_fee_from_period_start"] = row
    out["cost_stress"] = stress

    # Break-even flat one-way cost for the post-publication period (bisection).
    lo, hi = (float(x) for x in spec["costs"]["break_even_search_bps"])

    def act(bps: float) -> float:
        c = CostModel.flat(bps)
        return active_log_growth(
            run(_family(spec, uni)[0][1], data, spec, c, limits),
            run(EqualWeight(uni), data, spec, c, limits),
            post,
        )

    a_lo = act(lo)
    if a_lo <= 0:
        be = lo
    elif act(hi) > 0:
        be = hi
    else:
        for _ in range(14):
            mid = 0.5 * (lo + hi)
            if act(mid) > 0:
                lo = mid
            else:
                hi = mid
        be = 0.5 * (lo + hi)
    out["break_even_one_way_bps_post_pub"] = be

    # CAD reporting (USD assets held in a USD account; reporting only).
    if fx is not None:
        cad = {}
        per = periods["cad_reporting"]
        for name, res in [
            ("primary", primary),
            ("equal_weight_12", ew),
            ("market_vw_buy_and_hold", mkt),
            ("cash_usd_tbills", cashr),
        ]:
            r = to_cad(
                period_slice(
                    res.returns, [str(pd.Timestamp(per[0]) - pd.Timedelta(days=10)), per[1]]
                ),
                fx.rate,
            )
            r = period_slice(r, per)
            cad[name] = performance(r, pd.Series(0.0, index=r.index))
        out["cad_reporting"] = {
            "metrics": cad,
            "fx_forward_filled_sessions": fx.n_forward_filled,
            "fx_snapshot": fx.snapshot_id,
            "note": "Sharpe/Sortino here use a zero risk-free rate (no CAD T-bill series ingested yet).",
        }

    # Criteria (thresholds read from the preregistration only).
    ac = spec["acceptance_criteria"]
    eq_post = out["metrics"]["post_publication"]["equal_weight_12"]["max_drawdown"]
    pr_post = out["metrics"]["post_publication"]["primary"]["max_drawdown"]
    mom = [v for v in out["family"].values() if v["is_momentum"]]
    n_pos = int(sum(v["post_pub"]["ann_active_log_growth"] > 0 for v in mom))
    a5_rule = ac["A5_momentum_variants_with_positive_post_pub_active_growth"]
    p_key = "p_one_sided" if ac["A1_p_value"] == "unadjusted_primary" else "p_holm"
    a1_p = out["family"]["primary"]["post_pub"][p_key]
    crit = {
        "A1": {
            "value": a1_p,
            "threshold": f"< {ac['A1_primary_post_pub_bootstrap_p_below']} ({ac['A1_p_value']})",
            "pass": a1_p < ac["A1_primary_post_pub_bootstrap_p_below"],
        },
        "A2": {
            "value": out["family"]["primary"]["pre_pub_active_log_growth"],
            "threshold": "> 0",
            "pass": out["family"]["primary"]["pre_pub_active_log_growth"] > 0,
        },
        "A3": {
            "value": be,
            "threshold": f">= {ac['A3_break_even_one_way_bps_at_least']} bp",
            "pass": be >= ac["A3_break_even_one_way_bps_at_least"],
        },
        "A4": {
            "value": pr_post - eq_post,
            "threshold": f">= -{ac['A4_max_drawdown_not_worse_than_benchmark_by_more_than']}",
            "pass": pr_post - eq_post
            >= -ac["A4_max_drawdown_not_worse_than_benchmark_by_more_than"],
        },
        "A5": {
            "value": f"{n_pos} of {len(mom)}",
            "threshold": f">= {a5_rule['min_count']} of {a5_rule['of']}",
            "pass": count_threshold_pass(n_pos, len(mom), a5_rule),
        },
        "A6": {
            "value": out["tests"]["T3_dsr"]["dsr"],
            "threshold": f"> {ac['A6_deflated_sharpe_of_active_returns_above']}",
            "pass": out["tests"]["T3_dsr"]["dsr"]
            > ac["A6_deflated_sharpe_of_active_returns_above"],
        },
    }
    for v in crit.values():
        v["pass"] = bool(v["pass"])
    out["criteria"] = crit
    out["decision"] = decide({k: v["pass"] for k, v in crit.items()})
    out["_series"] = {
        "primary": primary,
        "equal_weight_12": ew,
        "market_vw_buy_and_hold": mkt,
        "cash": cashr,
        **{f"family:{k}": v for k, v in results.items() if k != "primary"},
    }
    return out


def decide(c: dict[str, bool]) -> str:
    """Decision rule, transcribed literally from the EXP-0001 preregistration text."""
    if all(c[k] for k in ("A1", "A2", "A3", "A4", "A5", "A6")):
        return "candidate for paper"
    if (not c["A1"] or not c["A6"]) and c["A2"] and c["A3"] and c["A5"]:
        return "retain for research"
    return "reject"
