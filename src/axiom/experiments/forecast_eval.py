"""EXP-0003-style analysis: probabilistic forecasts of h-session log returns (M3 entry).

Forecast origins are every h sessions (non-overlapping labels). Score differences are averaged
across assets per origin and tested with Newey–West HAC t-statistics (Diebold–Mariano style).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from axiom.experiments.market import ResearchData
from axiom.forecasting.distributions import LocationScale
from axiom.forecasting.models import constant_gaussian, ewma_student_t, h_period_labels
from axiom.stats.inference import newey_west_tstat
from axiom.stats.splits import assert_no_label_overlap, purged_walk_forward


def momentum_feature(log_ret: np.ndarray, origins: np.ndarray, window: int) -> np.ndarray:
    c = np.vstack([np.zeros((1, log_ret.shape[1])), np.cumsum(np.nan_to_num(log_ret), axis=0)])
    m = np.full((len(origins), log_ret.shape[1]), np.nan)
    ok = origins - window >= 0
    m[ok] = c[origins[ok] + 1] - c[origins[ok] - window + 1]
    return m


def fit_momentum_location(
    y_o: np.ndarray,
    mu_o: np.ndarray,
    m_o: np.ndarray,
    origins: np.ndarray,
    h: int,
    min_train: int,
    refit_every: int,
) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """Walk-forward pooled OLS of (y − μ_hist) = a + β·m + e; purged so labels end before test.

    Returns (a_path, β_path, log). The location forecast is μ_hist + a + β·m: the fitted intercept
    must be kept because μ_hist already contains β·E[m] (audit finding: dropping it biased F2 by
    −β·m̄ and cost ~20% of the true CRPS gain on synthetic data).
    """
    n = len(origins)
    beta_path = np.full(n, np.nan)
    alpha_path = np.full(n, np.nan)
    log = []
    # In origin units each label spans one origin step (h sessions): label_horizon = 1 origin.
    for sp in purged_walk_forward(n, label_horizon=1, min_train=min_train, test_size=refit_every):
        assert_no_label_overlap(sp, 1)
        # check in session units too: last training label ends at origin + h <= first test origin
        assert origins[sp.train[-1]] + h <= origins[sp.test[0]]
        tr = sp.train
        Y = (y_o[tr] - mu_o[tr]).ravel()
        X = m_o[tr].ravel()
        ok = np.isfinite(Y) & np.isfinite(X)
        if ok.sum() < 50:
            continue
        x, yv = X[ok], Y[ok]
        b = float(np.dot(x - x.mean(), yv - yv.mean()) / np.dot(x - x.mean(), x - x.mean()))
        a = float(yv.mean() - b * x.mean())
        beta_path[sp.test] = b
        alpha_path[sp.test] = a
        log.append(
            {
                "first_test_origin": int(origins[sp.test[0]]),
                "n_train_obs": int(ok.sum()),
                "alpha": a,
                "beta": b,
            }
        )
    return alpha_path, beta_path, log


def score_block(dist: LocationScale, y: np.ndarray, rows: np.ndarray) -> dict[str, Any]:
    d = LocationScale(dist.loc[rows], dist.scale[rows], dist.df)
    yy = y[rows]
    ls = d.logpdf(yy)
    cr = d.crps(yy)
    u = d.cdf(yy)
    ok = np.isfinite(ls) & np.isfinite(cr)
    cov = {}
    for lev in (0.5, 0.8, 0.9, 0.98):
        lo, hi = d.ppf((1 - lev) / 2), d.ppf(1 - (1 - lev) / 2)
        inside = (yy >= lo) & (yy <= hi)
        cov[str(lev)] = float(inside[ok].mean())
    hist, _ = np.histogram(u[ok], bins=10, range=(0, 1))
    hist = hist / hist.sum()
    return {
        "mean_log_score": float(ls[ok].mean()),
        "mean_crps": float(cr[ok].mean()),
        "n": int(ok.sum()),
        "coverage": cov,
        "pit_hist": hist.tolist(),
        "pit_max_abs_dev": float(np.max(np.abs(hist - 0.1))),
        "_ls": np.where(ok, ls, np.nan),
        "_crps": np.where(ok, cr, np.nan),
    }


def dm_test(a: np.ndarray, b: np.ndarray, lags: int, higher_is_better: bool) -> dict[str, float]:
    """Per-origin cross-asset mean score difference (a − b), HAC t; one-sided p for a better."""
    d = np.nanmean(a - b, axis=1)
    d = d[np.isfinite(d)]
    if not higher_is_better:
        d = -d
    m, _se, t = newey_west_tstat(d, lags)
    return {
        "mean_diff_a_better": m,
        "nw_t": t,
        "p_one_sided": float(1 - stats.norm.cdf(t)),
        "n_origins": len(d),
    }


def analyze(
    spec: dict,
    rd: ResearchData,
    limits: Any = None,
    fx: Any = None,
    n_boot_override: int | None = None,
) -> dict[str, Any]:
    data = rd.market
    dates = data.dates
    with np.errstate(invalid="ignore"):
        L = np.log1p(data.returns.to_numpy(dtype=float))
    h = int(spec["horizon_sessions"])
    y = h_period_labels(L, h)
    first = int(spec["warmup_sessions"])
    origins = np.arange(first, len(dates) - h, h)
    y_o = y[origins]
    mcfg = spec["models"]
    f0 = constant_gaussian(y, origins, h, int(mcfg["min_obs_labels"]))
    f1 = ewma_student_t(
        L,
        y,
        origins,
        h,
        int(mcfg["min_obs_labels"]),
        float(mcfg["ewma_lambda"]),
        float(mcfg["student_t_df"]),
    )
    m_o = momentum_feature(L, origins, int(mcfg["momentum_window_sessions"]))
    alpha_m, beta, beta_log = fit_momentum_location(
        y_o,
        f1.dist.loc,
        m_o,
        origins,
        h,
        int(mcfg["momentum_min_train_origins"]),
        int(mcfg["momentum_refit_every_origins"]),
    )
    mu2 = f1.dist.loc + alpha_m[:, None] + beta[:, None] * m_o
    f2 = ewma_student_t(
        L,
        y,
        origins,
        h,
        int(mcfg["min_obs_labels"]),
        float(mcfg["ewma_lambda"]),
        float(mcfg["student_t_df"]),
        mean=mu2,
    )
    names = {"F0_const_gaussian": f0, "F1_ewma_t": f1, "F2_ewma_t_momentum": f2}
    # Common evaluation sample: all models finite.
    valid = np.ones(len(origins), dtype=bool)
    for f in names.values():
        valid &= np.isfinite(f.dist.loc).all(axis=1) & np.isfinite(f.dist.scale).all(axis=1)
    out: dict[str, Any] = {
        "horizon": h,
        "n_origins_total": len(origins),
        "beta_refits": beta_log,
        "scores": {},
        "tests": {},
    }
    lags = int(spec["statistics"]["nw_lags"])
    for pname, per in spec["periods"].items():
        od = dates[origins]
        label_end = dates[origins + h]
        # Origin AND label end inside the period (audit: a 1998-12 origin's label reached 1999).
        rows = np.nonzero(
            valid & (od >= pd.Timestamp(per[0])) & (label_end <= pd.Timestamp(per[1]))
        )[0]
        sc = {k: score_block(f.dist, y_o, rows) for k, f in names.items()}
        out["scores"][pname] = {
            k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in sc.items()
        }
        out["scores"][pname]["period"] = {
            "start": str(od[rows[0]].date()),
            "end": str(od[rows[-1]].date()),
            "n_origins": len(rows),
            "n_assets": y_o.shape[1],
        }
        out["tests"][pname] = {
            "F1_vs_F0_log_score": dm_test(
                sc["F1_ewma_t"]["_ls"], sc["F0_const_gaussian"]["_ls"], lags, True
            ),
            "F1_vs_F0_crps": dm_test(
                sc["F1_ewma_t"]["_crps"], sc["F0_const_gaussian"]["_crps"], lags, False
            ),
            "F2_vs_F1_log_score": dm_test(
                sc["F2_ewma_t_momentum"]["_ls"], sc["F1_ewma_t"]["_ls"], lags, True
            ),
            "F2_vs_F1_crps": dm_test(
                sc["F2_ewma_t_momentum"]["_crps"], sc["F1_ewma_t"]["_crps"], lags, False
            ),
        }
    ac = spec["acceptance_criteria"]
    post, pre = out["tests"]["test"], out["tests"]["pre_test"]
    f1post = out["scores"]["test"]["F1_ewma_t"]
    alpha = float(spec["statistics"]["alpha_level"])
    lo, hi = ac["C2_F1_90pct_coverage_range"]
    crit = {
        "C1": {
            "value": post["F1_vs_F0_log_score"]["p_one_sided"],
            "threshold": f"< {alpha}",
            "pass": post["F1_vs_F0_log_score"]["p_one_sided"] < alpha,
        },
        "C2": {
            # Both components shown: the 2026-12-04 run displayed only coverage (inside its band)
            # although C2 failed on the PIT component.
            "value": f"cov90 {f1post['coverage']['0.9']:.4f}; PIT max dev "
            f"{f1post['pit_max_abs_dev']:.4f}",
            "coverage_90": f1post["coverage"]["0.9"],
            "pit_max_abs_dev": f1post["pit_max_abs_dev"],
            "threshold": f"in [{lo}, {hi}] and PIT dev <= {ac['C2_F1_pit_max_abs_dev']}",
            "pass": lo <= f1post["coverage"]["0.9"] <= hi
            and f1post["pit_max_abs_dev"] <= ac["C2_F1_pit_max_abs_dev"],
        },
        "C3": {
            "value": post["F2_vs_F1_crps"]["p_one_sided"],
            "threshold": f"< {alpha}",
            "pass": post["F2_vs_F1_crps"]["p_one_sided"] < alpha,
        },
        "C4": {
            "value": pre["F2_vs_F1_crps"]["mean_diff_a_better"],
            "threshold": "> 0",
            "pass": pre["F2_vs_F1_crps"]["mean_diff_a_better"] > 0,
        },
    }
    for v in crit.values():
        v["pass"] = bool(v["pass"])
    out["criteria"] = crit
    f1_dec = (
        "validated (risk-model baseline)"
        if crit["C1"]["pass"] and crit["C2"]["pass"]
        else ("retain for research" if crit["C1"]["pass"] else "reject")
    )
    f2_dec = (
        "validated (location signal)"
        if crit["C3"]["pass"] and crit["C4"]["pass"]
        else ("retain for research" if crit["C4"]["pass"] or crit["C3"]["pass"] else "reject")
    )
    out["decision"] = f"F1: {f1_dec}; F2: {f2_dec}"
    return out


def render(exp: dict[str, Any], res: dict[str, Any], manifest: dict[str, Any]) -> str:
    from axiom.experiments.common import fmt_num, fmt_pct
    from axiom.experiments.report import criteria_table

    L = [
        f"# {exp['id']} results — {exp['title']}\n",
        f"* Run id: `{manifest['run_id']}`  \n* Git commit: `{manifest['git_commit']}`  \n"
        f"* Preregistration sha256: `{manifest['prereg_sha256']}` (committed {manifest['prereg_committed_at']})  \n"
        f"* Holdout prior accesses: {manifest['ledger']['prior_accesses']}  \n"
        f"* Governance warnings: {manifest['governance_warnings'] or 'none'}\n",
        "**Research proxies (French portfolios); forecasts are evaluated out-of-sample with causal, "
        "purged estimation. No trading.**\n",
        f"## Decision: **{res['decision']}**\n",
        criteria_table(res["criteria"]),
        f"Horizon h = {res['horizon']} sessions; non-overlapping origins.\n",
    ]
    for pname, block in res["scores"].items():
        p = block["period"]
        L.append(
            f"## Scores — {pname} ({p['start']} → {p['end']}, {p['n_origins']} origins × {p['n_assets']} assets)\n"
        )
        L.append(
            "| model | mean log score | mean CRPS | cov50 | cov80 | cov90 | cov98 | PIT max dev |"
        )
        L.append("|---|---|---|---|---|---|---|---|")
        for k, v in block.items():
            if k.startswith("_") or k == "period":
                continue
            c = v["coverage"]
            L.append(
                f"| {k} | {fmt_num(v['mean_log_score'], 4)} | {fmt_num(v['mean_crps'], 5)} | "
                f"{fmt_pct(c['0.5'], 1)} | {fmt_pct(c['0.8'], 1)} | {fmt_pct(c['0.9'], 1)} | "
                f"{fmt_pct(c['0.98'], 1)} | {fmt_num(v['pit_max_abs_dev'], 3)} |"
            )
        L.append("")
        L.append(
            "| comparison | mean improvement | NW t | one-sided p | origins |\n|---|---|---|---|---|"
        )
        for k, v in res["tests"][pname].items():
            L.append(
                f"| {k} | {fmt_num(v['mean_diff_a_better'], 6)} | {fmt_num(v['nw_t'], 2)} | "
                f"{fmt_num(v['p_one_sided'], 4)} | {v['n_origins']} |"
            )
        L.append("")
    b = [r["beta"] for r in res["beta_refits"]]
    a = [r["alpha"] for r in res["beta_refits"]]
    if b:
        L.append(
            f"Momentum location μ_hist + a + β·m (walk-forward refits: {len(b)}): β first "
            f"{b[0]:.4f}, last {b[-1]:.4f}, min {min(b):.4f}, max {max(b):.4f}; a first "
            f"{a[0]:.5f}, last {a[-1]:.5f}.\n"
        )
    L.append("## Caveats\n\n* " + exp.get("holdout_note", "").strip())
    L.append(
        "* Scores evaluate forecasts of a research-proxy index (not a tradable instrument); "
        "a forecasting improvement is not by itself evidence of an economically exploitable edge."
    )
    L.append(
        "* All models are scored on a common (origin, asset) sample where F0, F1 and F2 are all "
        "defined, so the effective first pre-test origin is later than the preregistered start "
        "(F2 needs its minimum training origins); the actual span is shown in each heading. "
        "An origin belongs to a period only if its whole label lies inside the period."
    )
    L.append(
        "* NYSE traded on Saturdays until 1952: before then a 20-session horizon and the EWMA "
        "decay span fewer calendar days than after."
    )
    return "\n".join(L) + "\n"
