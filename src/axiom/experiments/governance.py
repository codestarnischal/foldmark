"""Preregistration integrity, run manifests and the holdout-access ledger."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import pandas as pd
import yaml


class GovernanceError(RuntimeError):
    pass


def _git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise GovernanceError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


@dataclass(frozen=True)
class Preregistration:
    path: Path
    sha256: str
    spec: dict[str, Any]
    git_commit: str
    committed_at: str  # commit time of the last change to the preregistration file


REPRODUCIBILITY_PATHS = ("src", "configs", "pyproject.toml", "uv.lock")


def imported_code_root() -> Path:
    """Repository that contains the *imported* axiom package (not an env-var override)."""
    import axiom

    here = Path(axiom.__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists() and (parent / "CLAUDE.md").exists():
            return parent
    raise GovernanceError(f"cannot locate repository for imported package at {here}")


def check_code_root(repo: Path) -> None:
    """Refuse to run if the git checks would inspect a different tree than the imported code."""
    code = imported_code_root()
    if code.resolve() != repo.resolve():
        raise GovernanceError(
            f"imported code lives in {code} but governance checks target {repo}; "
            "unset AXIOM_ROOT or run from the same checkout"
        )


def check_ledger_committed(repo: Path, ledger_rel: str) -> None:
    """Every prior ledger entry must be committed (deleting/editing history is detectable)."""
    p = repo / ledger_rel
    tracked = (
        subprocess.run(
            ["git", "-C", str(repo), "ls-files", "--error-unmatch", ledger_rel], capture_output=True
        ).returncode
        == 0
    )
    if p.exists() and not tracked:
        raise GovernanceError(f"{ledger_rel} exists but is not tracked; commit it before running")
    if tracked:
        if not p.exists():
            raise GovernanceError(f"{ledger_rel} is tracked but missing (history deleted?)")
        if _git(repo, "status", "--porcelain", "--", ledger_rel).strip():
            raise GovernanceError(
                f"{ledger_rel} differs from HEAD; commit prior entries before running"
            )


def prereg_timestamp_warnings(spec: dict[str, Any], committed_at: str) -> list[str]:
    """Flag self-reported preregistration times that are later than the git commit freezing them.

    Git commit time is the authoritative freeze time; a later self-reported time is a recording
    error that a reader could mistake for a post-run change (found in EXP-0001/0002 amendments).
    """
    out: list[str] = []
    frozen = pd.Timestamp(committed_at).tz_convert("UTC")
    stamps: list[tuple[str, Any]] = [("created_at_utc", spec.get("created_at_utc"))]
    for i, a in enumerate(spec.get("amendments") or []):
        if isinstance(a, dict):
            stamps.append((f"amendments[{i}].date_utc", a.get("date_utc")))
    for name, value in stamps:
        if value is None:
            continue
        ts = pd.Timestamp(str(value))
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        if ts > frozen:
            out.append(
                f"PREREG_TIMESTAMP_AFTER_COMMIT: {name}={value} is later than the commit that "
                f"froze the preregistration ({committed_at}); git time is authoritative"
            )
    return out


def load_preregistration(
    path: Path, repo: Path, *, allow_dirty_code: bool = False
) -> tuple[Preregistration, list[str]]:
    """Load a preregistration and enforce that it (and the code) are committed.

    Returns the preregistration and a list of governance warnings to embed in the report.
    """
    warnings: list[str] = []
    rel = path.resolve().relative_to(repo.resolve())
    try:
        _git(repo, "ls-files", "--error-unmatch", str(rel))
    except GovernanceError as exc:
        raise GovernanceError(
            f"preregistration {rel} is not tracked by git; commit it first"
        ) from exc
    if _git(repo, "status", "--porcelain", "--", str(rel)).strip():
        raise GovernanceError(
            f"preregistration {rel} has uncommitted changes; commit before running"
        )
    existing = [x for x in REPRODUCIBILITY_PATHS if (repo / x).exists()]
    dirty = _git(repo, "status", "--porcelain", "--untracked-files=all", "--", *existing).strip()
    if dirty:
        if not allow_dirty_code:
            raise GovernanceError(
                "uncommitted/untracked changes in src/, configs/ or the lockfile; "
                "commit for reproducibility"
            )
        warnings.append(
            "CODE_DIRTY: run used uncommitted code; results are not reproducible from git"
        )
    raw = path.read_bytes()
    spec = yaml.safe_load(raw)
    commit = _git(repo, "rev-parse", "HEAD").strip()
    committed_at = _git(repo, "log", "-1", "--format=%cI", "--", str(rel)).strip()
    warnings.extend(prereg_timestamp_warnings(spec, committed_at))
    return Preregistration(
        path, hashlib.sha256(raw).hexdigest(), spec, commit, committed_at
    ), warnings


def environment_manifest() -> dict[str, Any]:
    pkgs: dict[str, str | None] = {}
    for p in ["numpy", "pandas", "scipy", "pyarrow", "pydantic", "exchange-calendars", "axiom"]:
        try:
            pkgs[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pkgs[p] = None
    return {"python": sys.version.split()[0], "platform": platform.platform(), "packages": pkgs}


class HoldoutLedger:
    """Append-only JSONL record of every evaluation that touched a test period."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def entries(self, experiment_id: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]
        return [r for r in rows if experiment_id is None or r["experiment_id"] == experiment_id]

    def overlapping_accesses(
        self, experiment_id: str, datasets: list[str], period: list[str]
    ) -> list[dict[str, Any]]:
        """Prior runs of *other* experiments that evaluated any of ``datasets`` over a period
        overlapping ``period`` (their information may have informed this experiment)."""
        lo, hi = period
        out = []
        for e in self.entries():
            if e["experiment_id"] == experiment_id:
                continue
            if not set(e.get("datasets", [])) & set(datasets):
                continue
            for name, per in e.get("periods", {}).items():
                if per[0] <= hi and per[1] >= lo:
                    out.append(
                        {
                            "experiment_id": e["experiment_id"],
                            "run_id": e["run_id"],
                            "period_name": name,
                            "period": per,
                        }
                    )
        return out

    def record(
        self,
        *,
        experiment_id: str,
        run_id: str,
        prereg_sha256: str,
        git_commit: str,
        periods: dict[str, list[str]],
        primary_test_period: str,
        datasets: list[str] | None = None,
    ) -> dict[str, Any]:
        prior = self.entries(experiment_id)
        test_period = periods[primary_test_period]
        overlaps = self.overlapping_accesses(experiment_id, datasets or [], test_period)
        entry = {
            "experiment_id": experiment_id,
            "run_id": run_id,
            "recorded_at_utc": datetime.now(UTC).isoformat(),
            "prereg_sha256": prereg_sha256,
            "git_commit": git_commit,
            "periods": periods,
            "primary_test_period": primary_test_period,
            "datasets": sorted(datasets or []),
            "prior_accesses": len(prior),
            "overlapping_prior_accesses_by_other_experiments": overlaps,
            "prereg_changed_since_first_access": bool(prior)
            and any(p["prereg_sha256"] != prereg_sha256 for p in prior),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry
