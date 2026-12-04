"""Location-scale predictive distributions with proper scoring rules.

Closed-form CRPS (Gneiting & Raftery 2007; standard forms as implemented in scoringRules):
* Gaussian: CRPS(N(μ,σ²), y) = σ [ z(2Φ(z) − 1) + 2φ(z) − 1/√π ],  z = (y−μ)/σ.
* Student-t (ν > 1): CRPS = σ [ z(2F_ν(z) − 1) + 2 f_ν(z)(ν + z²)/(ν − 1)
                              − 2√ν B(1/2, ν − 1/2) / ((ν − 1) B(1/2, ν/2)²) ].
Both are verified against numerical integration of ∫(F(x) − 1{y ≤ x})² dx in the tests.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import special, stats


@dataclass(frozen=True)
class LocationScale:
    loc: np.ndarray
    scale: np.ndarray
    df: float | None = None  # None -> Gaussian

    def __post_init__(self) -> None:
        if np.any(np.asarray(self.scale) <= 0):
            raise ValueError("scale must be positive")
        if self.df is not None and self.df <= 1:
            raise ValueError("df must exceed 1 for a finite mean / CRPS")

    def _z(self, y: np.ndarray) -> np.ndarray:
        return (np.asarray(y, dtype=float) - self.loc) / self.scale

    def logpdf(self, y: np.ndarray) -> np.ndarray:
        z = self._z(y)
        base = stats.norm.logpdf(z) if self.df is None else stats.t.logpdf(z, self.df)
        return base - np.log(self.scale)

    def cdf(self, y: np.ndarray) -> np.ndarray:
        z = self._z(y)
        return stats.norm.cdf(z) if self.df is None else stats.t.cdf(z, self.df)

    def ppf(self, q: float | np.ndarray) -> np.ndarray:
        zq = stats.norm.ppf(q) if self.df is None else stats.t.ppf(q, self.df)
        return self.loc + self.scale * zq

    def crps(self, y: np.ndarray) -> np.ndarray:
        z = self._z(y)
        if self.df is None:
            c = z * (2 * stats.norm.cdf(z) - 1) + 2 * stats.norm.pdf(z) - 1 / np.sqrt(np.pi)
        else:
            nu = self.df
            c = (
                z * (2 * stats.t.cdf(z, nu) - 1)
                + 2 * stats.t.pdf(z, nu) * (nu + z**2) / (nu - 1)
                - 2
                * np.sqrt(nu)
                * special.beta(0.5, nu - 0.5)
                / ((nu - 1) * special.beta(0.5, nu / 2) ** 2)
            )
        return self.scale * c


def interval_coverage(dist: LocationScale, y: np.ndarray, level: float) -> float:
    lo = dist.ppf((1 - level) / 2)
    hi = dist.ppf(1 - (1 - level) / 2)
    y = np.asarray(y, dtype=float)
    return float(np.mean((y >= lo) & (y <= hi)))


def pit_histogram(dist: LocationScale, y: np.ndarray, bins: int = 10) -> np.ndarray:
    """Relative frequencies of PIT values in equal bins (uniform if calibrated)."""
    u = dist.cdf(y)
    h, _ = np.histogram(u, bins=bins, range=(0.0, 1.0))
    return h / max(h.sum(), 1)
