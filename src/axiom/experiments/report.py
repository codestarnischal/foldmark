"""Markdown rendering of experiment results (numbers come only from the analysis dict)."""

from __future__ import annotations

from typing import Any

from axiom.experiments.common import fmt_num, fmt_pct

METRIC_ROWS = [
    ("CAGR", "cagr", "pct"),
    ("Ann. log growth", "ann_log_growth", "pct"),
    ("Ann. vol", "ann_vol", "pct"),
    ("Sharpe (vs T-bill)", "sharpe", "num"),
    ("Sortino", "sortino", "num"),
    ("Max drawdown", "max_drawdown", "pct"),
    ("Calmar", "calmar", "num"),
    ("CVaR95 daily", "cvar95_daily", "pct"),
    ("CVaR95 monthly", "cvar95_monthly", "pct"),
    ("Worst month", "worst_month", "pct"),
    ("Turnover / yr (buys+sells)", "turnover_ann", "num"),
    ("Cost drag / yr", "cost_drag_ann", "pct"),
    ("Avg exposure", "avg_exposure", "pct"),
    ("Active log growth vs bench", "active_ann_log_growth", "pct"),
    ("Tracking error", "tracking_error", "pct"),
    ("Information ratio", "information_ratio", "num"),
    ("Alpha (monthly OLS, ann.)", "alpha_ann_monthly_ols", "pct"),
    ("Alpha t (NW3)", "alpha_t_nw3", "num"),
    ("Beta", "beta", "num"),
]


COMMON_CAVEATS = (
    "* Taxes are excluded: no Canadian capital-gains, US withholding on dividends (15% treaty rate "
    "outside registered accounts / RRSP exemption), or account-type effects are modelled. Results "
    "are pre-tax gross of account fees.",
    "* FX conversion costs are excluded: the CAD view marks a USD account in CAD at the daily "
    "FRED DEXCAUS rate (H.10 noon buying rate in New York) and assumes no CAD<->USD conversions "
    "(no conversion spread or Norbert's gambit).",
    "* French industry portfolios are not directly tradable; no tradable-instrument tracking "
    "error, borrow, or capacity effects are modelled.",
)


def metrics_table(
    block: dict[str, dict], names: list[str], relabel: dict[str, str] | None = None
) -> str:
    head = "| metric | " + " | ".join(names) + " |\n|---|" + "---|" * len(names) + "\n"
    rows = []
    for label, key, kind in METRIC_ROWS:
        vals = []
        for n in names:
            v = block.get(n, {}).get(key)
            vals.append(fmt_pct(v) if kind == "pct" else fmt_num(v))
        if all(v == "n/a" for v in vals):
            continue
        label = (relabel or {}).get(label, label)
        rows.append(f"| {label} | " + " | ".join(vals) + " |")
    first = block[names[0]]
    return (
        f"Period {first['start']} → {first['end']} ({first['n_sessions']} sessions)\n\n"
        + head
        + "\n".join(rows)
        + "\n"
    )


def criteria_table(crit: dict[str, dict]) -> str:
    lines = ["| criterion | value | threshold | result |", "|---|---|---|---|"]
    for k, v in crit.items():
        val = v["value"]
        vs = fmt_num(val, 4) if isinstance(val, float) else str(val)
        lines.append(f"| {k} | {vs} | {v['threshold']} | {'PASS' if v['pass'] else 'FAIL'} |")
    return "\n".join(lines) + "\n"


def render(exp: dict[str, Any], res: dict[str, Any], manifest: dict[str, Any]) -> str:
    L: list[str] = []
    L.append(f"# {exp['id']} results — {exp['title']}\n")
    L.append(
        f"* Run id: `{manifest['run_id']}`  \n* Git commit: `{manifest['git_commit']}`  \n"
        f"* Preregistration sha256: `{manifest['prereg_sha256']}` (committed {manifest['prereg_committed_at']})  \n"
        f"* Data: "
        + "; ".join(
            f"{k} `{v.get('snapshot_id', '')[:12]}` {v.get('dataset_version', '')}"
            for k, v in manifest["data"].items()
            if isinstance(v, dict) and "snapshot_id" in v
        )
        + f"  \n* Holdout: prior accesses of this experiment's test period = {manifest['ledger']['prior_accesses']}"
        f"; preregistration changed since first access = {manifest['ledger']['prereg_changed_since_first_access']}  \n"
        f"* Governance warnings: {manifest['governance_warnings'] or 'none'}\n"
    )
    L.append(
        "**All market data are historical research proxies (Kenneth French portfolios), not "
        "tradable instruments. Simulated results; no real orders. Costs are modelled assumptions.**\n"
    )
    L.append(f"## Decision: **{res['decision'].upper()}**\n")
    L.append(criteria_table(res["criteria"]))
    L.append("## Primary hypothesis\n")
    L.append(exp["hypothesis"].strip() + "\n")
    for pname in ["post_publication", "pre_publication"]:
        L.append(f"## Performance — {pname.replace('_', ' ')} (USD)\n")
        names = list(res["metrics"][pname].keys())
        L.append(metrics_table(res["metrics"][pname], names))
    L.append("## Statistical tests\n")
    for k, v in res["tests"].items():
        if k == "ic":
            for per, d in v.items():
                L.append(
                    f"* IC ({per}): mean {fmt_num(d['mean_ic'], 4)}, NW t {fmt_num(d['nw_t'], 2)}, "
                    f"months {d['n_months']}, share>0 {fmt_pct(d['share_positive'], 1)}"
                )
        elif "dsr" in v:
            L.append(
                f"* {k}: per-period SR {fmt_num(v['sr_per_period'], 4)}, SR0 {fmt_num(v['sr0_per_period'], 4)}, "
                f"PSR(>0) {fmt_num(v['psr_vs_0'], 3)}, DSR {fmt_num(v['dsr'], 3)} (N={v['n_trials']}, "
                f"skew {fmt_num(v['skew'], 2)}, kurt {fmt_num(v['kurtosis'], 1)})"
            )
        else:
            L.append(
                f"* {k}: ann. active log growth {fmt_pct(v['ann_active_log_growth'])}, "
                f"95% CI [{fmt_pct(v['ci95_low_ann'])}, {fmt_pct(v['ci95_high_ann'])}], "
                f"one-sided p {fmt_num(v['p_one_sided'], 4)} (stationary bootstrap, block "
                f"{v['mean_block']:.0f}, B={v['n_boot']})"
            )
    L.append("")
    L.append("## Preregistered family (no post-hoc selection)\n")
    fam = res["family"]
    first = next(iter(fam.values()))
    keys = [k for k in first if k not in ("post_pub", "post_pub_metrics", "is_momentum")]
    if "post_pub" in first:
        L.append(
            "| config | post-pub active log growth | 95% CI | p | p (Holm) | pre-pub active | post-pub turnover/yr |"
        )
        L.append("|---|---|---|---|---|---|---|")
        for name, v in fam.items():
            pp = v["post_pub"]
            L.append(
                f"| {name} | {fmt_pct(pp['ann_active_log_growth'])} | [{fmt_pct(pp['ci95_low_ann'])}, "
                f"{fmt_pct(pp['ci95_high_ann'])}] | {fmt_num(pp['p_one_sided'], 4)} | "
                f"{fmt_num(pp['p_holm'], 4)} | {fmt_pct(v['pre_pub_active_log_growth'])} | "
                f"{fmt_num(v['post_pub_metrics'].get('turnover_ann'), 2)} |"
            )
    else:
        L.append("| config | " + " | ".join(keys) + " |")
        L.append("|---|" + "---|" * len(keys))
        for name, v in fam.items():
            L.append(
                f"| {name} | "
                + " | ".join(
                    fmt_num(v[k], 4) if isinstance(v[k], float) else str(v[k]) for k in keys
                )
                + " |"
            )
    L.append("")
    L.append("## Cost sensitivity (annualised active log growth vs comparator)\n")
    L.append("| scenario | post-pub | pre-pub |\n|---|---|---|")
    for k, v in res["cost_stress"].items():
        L.append(f"| {k} | {fmt_pct(v['post_pub_active'])} | {fmt_pct(v['pre_pub_active'])} |")
    if "break_even_one_way_bps_post_pub" in res:
        L.append(
            f"\nBreak-even flat one-way cost (post-pub): **{res['break_even_one_way_bps_post_pub']:.1f} bp**\n"
        )
    if "cad_reporting" in res:
        cr = res["cad_reporting"]
        L.append("## CAD-denominated view (USD assets in a USD account, marked in CAD)\n")
        L.append(
            f"FX: FRED DEXCAUS snapshot `{cr['fx_snapshot'][:12]}`; forward-filled sessions: "
            f"{cr['fx_forward_filled_sessions']}. {cr['note']}\n"
        )
        L.append(
            metrics_table(
                cr["metrics"],
                list(cr["metrics"].keys()),
                relabel={"Sharpe (vs T-bill)": "Sharpe (zero rf)", "Sortino": "Sortino (zero rf)"},
            )
        )
    L.append("## Caveats\n")
    L.append("* " + exp.get("holdout_note", "").strip())
    L.append(
        "* "
        + exp["data"]
        .get("availability_assumption", "French portfolios are research proxies.")
        .strip()
        if isinstance(exp["data"].get("availability_assumption"), str)
        else "* French portfolios are research proxies."
    )
    L.append(
        "* Daily French returns are rounded to 0.01%; RF switched source in 2024-06 (Ibbotson → ICE BofA)."
    )
    L.append(
        "* Pre-1999 costs assume trading underlying stocks (no ETFs existed); treat as hypothetical."
    )
    L.extend(COMMON_CAVEATS)
    return "\n".join(L) + "\n"
