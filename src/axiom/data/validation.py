"""Deterministic data-quality checks. Each check returns ``QualityIssue`` records.

Severity semantics (fail closed):
* CRITICAL — dataset must not be used for decisions or reported results.
* WARNING  — usable, but the issue must appear in reports.
* INFO     — descriptive.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum

import numpy as np
import pandas as pd


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass
class QualityIssue:
    severity: Severity
    code: str
    message: str
    count: int = 0
    examples: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = str(self.severity)
        return d


class DataQualityError(RuntimeError):
    def __init__(self, issues: list[QualityIssue]):
        self.issues = issues
        msg = "; ".join(f"{i.code}: {i.message}" for i in issues if i.severity == Severity.CRITICAL)
        super().__init__(msg)


def _examples(idx: pd.Index, n: int = 5) -> list[str]:
    return [str(x) for x in list(idx[:n])]


def check_index(index: pd.Index, name: str) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    if not isinstance(index, pd.DatetimeIndex):
        issues.append(QualityIssue(Severity.CRITICAL, "INDEX_NOT_DATETIME", f"{name}: index type"))
        return issues
    if index.has_duplicates:
        dup = index[index.duplicated()]
        issues.append(
            QualityIssue(
                Severity.CRITICAL,
                "DUPLICATE_DATES",
                f"{name}: duplicates",
                len(dup),
                _examples(dup),
            )
        )
    if not index.is_monotonic_increasing:
        issues.append(QualityIssue(Severity.CRITICAL, "UNSORTED_DATES", f"{name}: not sorted"))
    return issues


def validate_return_panel(
    df: pd.DataFrame,
    name: str,
    *,
    extreme_abs_return: float = 0.25,
    stale_run_length: int = 5,
) -> list[QualityIssue]:
    """Checks for a panel of simple (decimal) returns."""
    issues = check_index(df.index, name)
    vals = df.to_numpy(dtype=float)
    n_nan = int(np.isnan(vals).sum())
    if n_nan:
        cols = df.columns[np.isnan(vals).any(axis=0)]
        issues.append(
            QualityIssue(
                Severity.WARNING,
                "MISSING_VALUES",
                f"{name}: {n_nan} missing values",
                n_nan,
                [str(c) for c in cols[:5]],
            )
        )
    impossible = vals <= -1.0
    if np.any(impossible):
        rows = df.index[impossible.any(axis=1)]
        issues.append(
            QualityIssue(
                Severity.CRITICAL,
                "RETURN_LE_MINUS_100PCT",
                f"{name}: simple return <= -100% (impossible for long-only portfolio)",
                int(impossible.sum()),
                _examples(rows),
            )
        )
    extreme = np.abs(np.nan_to_num(vals)) > extreme_abs_return
    if np.any(extreme):
        rows = df.index[extreme.any(axis=1)]
        issues.append(
            QualityIssue(
                Severity.WARNING,
                "EXTREME_RETURNS",
                f"{name}: |return| > {extreme_abs_return:.0%} (kept, flagged)",
                int(extreme.sum()),
                _examples(rows),
            )
        )
    # Stale runs: identical consecutive values (excluding NaN) for >= stale_run_length sessions.
    k = stale_run_length - 1  # number of consecutive equalities in a run of length k+1
    stale_count = 0
    stale_examples: list[str] = []
    if len(df) > k >= 1:
        same = (vals[1:] == vals[:-1]).astype(np.int64)  # NaN != NaN, so NaN never counts
        csum = np.vstack([np.zeros((1, same.shape[1]), dtype=np.int64), np.cumsum(same, axis=0)])
        full = (csum[k:] - csum[:-k]) == k  # window of k equalities ending at row i+k
        starts = full & ~np.vstack([np.zeros((1, full.shape[1]), dtype=bool), full[:-1]])
        stale_count = int(starts.sum())
        for r, c in zip(*np.nonzero(starts), strict=True):
            if len(stale_examples) >= 5:
                break
            stale_examples.append(f"{df.columns[c]}@{df.index[r + k].date()}")
    if stale_count:
        issues.append(
            QualityIssue(
                Severity.WARNING,
                "STALE_RUNS",
                f"{name}: runs of >= {stale_run_length} identical returns",
                stale_count,
                stale_examples,
            )
        )
    return issues


def validate_fx_series(
    s: pd.Series, name: str, *, lo: float = 0.5, hi: float = 3.0, jump_log: float = 0.05
) -> list[QualityIssue]:
    issues = check_index(s.index, name)
    x = s.dropna()
    if (x <= 0).any():
        issues.append(QualityIssue(Severity.CRITICAL, "NONPOSITIVE_FX", f"{name}: <= 0 values"))
    out = x[(x < lo) | (x > hi)]
    if len(out):
        issues.append(
            QualityIssue(
                Severity.CRITICAL,
                "FX_OUT_OF_RANGE",
                f"{name}: outside [{lo}, {hi}]",
                len(out),
                _examples(out.index),
            )
        )
    lr = np.log(x).diff().abs()
    jumps = lr[lr > jump_log]
    if len(jumps):
        issues.append(
            QualityIssue(
                Severity.WARNING,
                "FX_JUMPS",
                f"{name}: |daily log change| > {jump_log}",
                len(jumps),
                _examples(jumps.index),
            )
        )
    n_missing = int(s.isna().sum())
    if n_missing:
        issues.append(
            QualityIssue(
                Severity.INFO,
                "FX_MISSING_DAYS",
                f"{name}: {n_missing} dates without a fixing (holidays)",
                n_missing,
            )
        )
    return issues


@dataclass(frozen=True)
class CrossCheck:
    name: str
    n_overlap: int
    median_abs_rel_diff: float
    p99_abs_rel_diff: float
    max_abs_rel_diff: float
    max_date: str | None
    tolerance: float
    passed: bool


def cross_check(a: pd.Series, b: pd.Series, name: str, tolerance: float) -> CrossCheck:
    """Compare two sources of (nominally) the same quantity on overlapping dates."""
    j = pd.concat([a, b], axis=1, join="inner").dropna()
    if j.empty:
        return CrossCheck(name, 0, np.nan, np.nan, np.nan, None, tolerance, False)
    rel = (j.iloc[:, 0] / j.iloc[:, 1] - 1.0).abs()
    return CrossCheck(
        name=name,
        n_overlap=len(j),
        median_abs_rel_diff=float(rel.median()),
        p99_abs_rel_diff=float(rel.quantile(0.99)),
        max_abs_rel_diff=float(rel.max()),
        max_date=str(rel.index[int(np.argmax(rel.to_numpy()))].date()),
        tolerance=tolerance,
        passed=bool(rel.quantile(0.99) <= tolerance),
    )


def daily_vs_monthly(daily: pd.DataFrame, monthly: pd.DataFrame) -> pd.DataFrame:
    """Compound daily returns within calendar months and diff against provider monthly returns.

    Differences arise from rounding and because monthly value-weighted returns use
    start-of-month weights; large differences indicate a parsing or data problem.
    """
    di = pd.DatetimeIndex(daily.index)
    comp = (1.0 + daily).groupby([di.year, di.month]).prod() - 1.0
    comp.index = pd.DatetimeIndex(
        [pd.Timestamp(year=y, month=m, day=1) + pd.offsets.MonthEnd(0) for y, m in comp.index]
    )
    common = comp.index.intersection(pd.DatetimeIndex(monthly.index))
    cols = [c for c in monthly.columns if c in comp.columns]
    return comp.loc[common, cols] - monthly.loc[common, cols]


def raise_if_critical(issues: list[QualityIssue]) -> None:
    if any(i.severity == Severity.CRITICAL for i in issues):
        raise DataQualityError(issues)
