"""Deterministic, independent risk engine with veto authority (reference/AXIOM_ORIGINAL.md §8).

The engine validates *target weights* before any (simulated) execution. It never reads
forecasts or model internals, and its limits are loaded from versioned configuration that
agents may not write. If limits are absent, only research mode is permitted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field


class RiskDecision(StrEnum):
    APPROVED = "APPROVED"
    VETOED = "VETOED"


class ReasonCode(StrEnum):
    NON_FINITE_WEIGHT = "NON_FINITE_WEIGHT"
    NEGATIVE_WEIGHT = "NEGATIVE_WEIGHT"  # long-only policy
    GROSS_EXPOSURE_ABOVE_LIMIT = "GROSS_EXPOSURE_ABOVE_LIMIT"  # no leverage
    POSITION_ABOVE_LIMIT = "POSITION_ABOVE_LIMIT"
    TOO_MANY_POSITIONS = "TOO_MANY_POSITIONS"
    UNKNOWN_INSTRUMENT = "UNKNOWN_INSTRUMENT"
    STALE_OR_MISSING_DATA = "STALE_OR_MISSING_DATA"
    LIMITS_UNSET = "LIMITS_UNSET"


class RiskLimits(BaseModel):
    """Versioned limits. Units: weights are fractions of current portfolio value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    mode: str = Field(pattern=r"^(research|paper)$")  # 'live' is deliberately not representable
    long_only: bool = True
    max_gross_exposure: float = Field(1.0, gt=0, le=1.0)  # <= 1: unleveraged, fully funded
    max_position_weight: float = Field(gt=0, le=1.0)
    max_positions: int = Field(gt=0)
    weight_tolerance: float = Field(1e-9, ge=0, le=1e-6)


def load_limits(path: Path) -> RiskLimits:
    return RiskLimits.model_validate(yaml.safe_load(path.read_text()))


@dataclass(frozen=True)
class RiskCheck:
    decision: RiskDecision
    reasons: tuple[ReasonCode, ...] = field(default_factory=tuple)

    @property
    def approved(self) -> bool:
        return self.decision == RiskDecision.APPROVED


def check_target_weights(
    weights: np.ndarray,
    limits: RiskLimits | None,
    *,
    data_fresh: np.ndarray | None = None,
    known: np.ndarray | None = None,
) -> RiskCheck:
    """Validate a target weight vector (cash is the residual 1 - sum(weights)).

    ``data_fresh[i]`` must be True for every instrument with a non-zero target weight.
    """
    if limits is None:
        return RiskCheck(RiskDecision.VETOED, (ReasonCode.LIMITS_UNSET,))
    w = np.asarray(weights, dtype=float)
    reasons: list[ReasonCode] = []
    tol = limits.weight_tolerance
    if not np.all(np.isfinite(w)):
        reasons.append(ReasonCode.NON_FINITE_WEIGHT)
        return RiskCheck(RiskDecision.VETOED, tuple(reasons))
    if limits.long_only and np.any(w < -tol):
        reasons.append(ReasonCode.NEGATIVE_WEIGHT)
    if np.abs(w).sum() > limits.max_gross_exposure + tol:
        reasons.append(ReasonCode.GROSS_EXPOSURE_ABOVE_LIMIT)
    if np.any(np.abs(w) > limits.max_position_weight + tol):
        reasons.append(ReasonCode.POSITION_ABOVE_LIMIT)
    if int((np.abs(w) > tol).sum()) > limits.max_positions:
        reasons.append(ReasonCode.TOO_MANY_POSITIONS)
    active = np.abs(w) > tol
    if known is not None and np.any(active & ~np.asarray(known, dtype=bool)):
        reasons.append(ReasonCode.UNKNOWN_INSTRUMENT)
    if data_fresh is not None and np.any(active & ~np.asarray(data_fresh, dtype=bool)):
        reasons.append(ReasonCode.STALE_OR_MISSING_DATA)
    if reasons:
        return RiskCheck(RiskDecision.VETOED, tuple(reasons))
    return RiskCheck(RiskDecision.APPROVED, ())
