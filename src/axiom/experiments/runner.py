"""Run a preregistered experiment end to end with full provenance."""

from __future__ import annotations

import io
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from axiom.backtest.engine import MarketData
from axiom.experiments import forecast_eval, trend, xs_momentum
from axiom.experiments import report as report_mod
from axiom.experiments.governance import (
    GovernanceError,
    HoldoutLedger,
    check_code_root,
    check_ledger_committed,
    environment_manifest,
    load_preregistration,
)
from axiom.experiments.market import ResearchData, build_research_data, reporting_fx
from axiom.paths import artifacts_dir, repo_root
from axiom.risk.engine import load_limits

ANALYSES = {
    "xs_momentum": xs_momentum.analyze,
    "trend_filter": trend.analyze,
    "forecast_eval": forecast_eval.analyze,
}


def _jsonable(o: Any) -> Any:
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o)
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


PREFLIGHT_N_BOOT = 20


def synthetic_like(rd: ResearchData, seed: int = 0) -> ResearchData:
    """Synthetic returns on the real session calendar and column layout (SYNTHETIC; no outcomes).

    Keeps the real missing-data mask (an availability fact, not an outcome) so code paths that
    depend on data gaps are exercised. Used only for the pre-access preflight.
    """
    real = rd.market.returns
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0003, 0.01, size=real.shape)
    syn = pd.DataFrame(
        np.where(np.isfinite(real.to_numpy(dtype=float)), noise, np.nan),
        index=real.index,
        columns=real.columns,
    )
    cash = pd.Series(0.0001, index=real.index, name=rd.market.cash_returns.name)
    return ResearchData(MarketData(syn, cash), list(rd.universe), dict(rd.provenance))


def _outputs(kind: str, spec: dict, res: dict, manifest: dict) -> tuple[str, str, str]:
    renderer = forecast_eval.render if kind == "forecast_eval" else report_mod.render
    md = renderer(spec, res, manifest)
    res_json = json.dumps(_jsonable(res), indent=2, default=str)
    man_json = json.dumps(_jsonable(manifest), indent=2, default=str)
    for key in ("decision", "criteria"):
        if key not in res:
            raise GovernanceError(f"analysis result lacks '{key}'")
    return md, res_json, man_json


def _series_frames(res: dict) -> dict[str, pd.DataFrame]:
    series = res.get("_series")
    if not series:
        return {}
    return {
        "daily_returns.parquet": pd.DataFrame({k: v.returns for k, v in series.items()}),
        "decision_log_primary.parquet": series["primary"].decision_log,
        "trade_log_primary.parquet": series["primary"].trade_log,
        "weights_primary.parquet": series["primary"].weights,
    }


def preflight(
    kind: str, spec: dict, rd: ResearchData, limits: Any, fx: Any, manifest: dict
) -> None:
    """Run analysis, rendering and serialisation end to end on SYNTHETIC returns.

    Must succeed before the holdout access is recorded, so a crash can never consume a
    confirmatory run (audit finding: EXP-0003 would have crashed after the ledger write).
    """
    try:
        res = ANALYSES[kind](spec, synthetic_like(rd), limits, fx, n_boot_override=PREFLIGHT_N_BOOT)
        dummy = {
            **manifest,
            "ledger": {"prior_accesses": 0, "prereg_changed_since_first_access": False},
        }
        _outputs(kind, spec, res, dummy)
        for frame in _series_frames(res).values():
            frame.to_parquet(io.BytesIO())
    except Exception as exc:
        raise GovernanceError(
            f"preflight on synthetic data failed ({type(exc).__name__}: {exc}); "
            "no holdout access was recorded"
        ) from exc


def run_experiment(
    experiment_id: str, *, allow_dirty_code: bool = False, n_boot_override: int | None = None
) -> dict[str, Any]:
    repo = repo_root()
    cfg = yaml.safe_load((repo / "configs" / "research.yaml").read_text())
    path = repo / "research" / "preregistrations" / f"{experiment_id}.yaml"
    check_code_root(repo)
    check_ledger_committed(repo, cfg["holdout_ledger"])
    prereg, warnings = load_preregistration(path, repo, allow_dirty_code=allow_dirty_code)
    spec = prereg.spec
    if spec["id"] != experiment_id:
        raise ValueError("preregistration id does not match file name")
    if n_boot_override:
        warnings.append(
            f"DEVIATION: n_boot overridden to {n_boot_override} (preregistered "
            f"{((spec.get('statistics') or {}).get('bootstrap') or {}).get('n_boot')}); "
            "not a confirmatory run"
        )
    limits = load_limits(repo / cfg["risk_limits_file"])
    kind = spec["kind"]
    if kind not in ANALYSES:
        raise GovernanceError(f"unknown experiment kind {kind}")
    rd = build_research_data(
        spec["data"]["returns_dataset"],
        spec["data"]["factors_dataset"],
        include_universe=(kind != "trend_filter"),
        cash_rf_monthly_dataset=spec["data"].get("cash_rf_monthly_dataset"),
    )
    fx = reporting_fx(
        spec["data"]["fx_dataset"], rd.market.dates, int(cfg["fx_max_forward_fill_sessions"])
    )

    started = datetime.now(UTC)
    run_id = started.strftime("%Y%m%dT%H%M%SZ") + "-" + prereg.sha256[:8]
    boot = (spec.get("statistics") or {}).get("bootstrap") or {}
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "experiment_id": experiment_id,
        "started_at_utc": started.isoformat(),
        "elapsed_seconds": None,
        "git_commit": prereg.git_commit,
        "prereg_sha256": prereg.sha256,
        "prereg_committed_at": prereg.committed_at,
        "data": {
            **rd.provenance,
            "fx": {"snapshot_id": fx.snapshot_id, "dataset_version": spec["data"]["fx_dataset"]},
        },
        "risk_limits_version": limits.version,
        "seeds": {"bootstrap": boot.get("seed")},
        "environment": environment_manifest(),
        "ledger": None,
        "governance_warnings": warnings,
    }
    preflight(kind, spec, rd, limits, fx, manifest)
    ledger = HoldoutLedger(repo / cfg["holdout_ledger"])
    # The access is recorded before results are computed: evaluating IS the access.
    test_name = spec.get("primary_test_period", "post_publication")
    datasets = sorted({v for k, v in spec["data"].items() if k.endswith("dataset")})
    entry = ledger.record(
        experiment_id=experiment_id,
        run_id=run_id,
        prereg_sha256=prereg.sha256,
        git_commit=prereg.git_commit,
        periods=spec["periods"],
        primary_test_period=test_name,
        datasets=datasets,
    )
    if entry["prior_accesses"] > 0:
        warnings.append(
            f"HOLDOUT_REUSED: test period previously evaluated "
            f"{entry['prior_accesses']} time(s) by this experiment; not confirmatory"
        )
    if entry["overlapping_prior_accesses_by_other_experiments"]:
        ids = sorted(
            {o["experiment_id"] for o in entry["overlapping_prior_accesses_by_other_experiments"]}
        )
        warnings.append(
            f"TEST_DATA_PREVIOUSLY_VIEWED: the same datasets over an overlapping test "
            f"period were evaluated earlier by {ids} (different hypotheses)"
        )
    t0 = time.perf_counter()
    res = ANALYSES[kind](spec, rd, limits, fx, n_boot_override=n_boot_override)
    elapsed = time.perf_counter() - t0
    manifest["elapsed_seconds"] = round(elapsed, 2)
    manifest["ledger"] = entry
    md, res_json, man_json = _outputs(kind, spec, res, manifest)

    out_dir = artifacts_dir() / experiment_id / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(res_json)
    (out_dir / "manifest.json").write_text(man_json)
    (out_dir / "report.md").write_text(md)
    for fname, frame in _series_frames(res).items():
        frame.to_parquet(out_dir / fname)

    tracked = repo / cfg["results_dir"] / experiment_id / run_id
    tracked.mkdir(parents=True, exist_ok=True)
    (tracked / "results.json").write_text(res_json)
    (tracked / "manifest.json").write_text(man_json)
    (tracked / "report.md").write_text(md)
    return {
        "run_id": run_id,
        "decision": res["decision"],
        "report_path": str(tracked / "report.md"),
        "artifacts": str(out_dir),
        "criteria": res["criteria"],
    }


def latest_report(experiment_id: str) -> Path | None:
    d = repo_root() / "research" / "results" / experiment_id
    if not d.exists():
        return None
    runs = sorted(p for p in d.iterdir() if p.is_dir())
    return runs[-1] / "report.md" if runs else None
