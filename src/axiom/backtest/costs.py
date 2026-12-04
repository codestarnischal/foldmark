"""Transaction cost model (fractions of traded notional; fixed fees in wealth units)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class CostModel:
    """Proportional one-way cost schedule plus an optional fixed fee per traded instrument.

    ``schedule``: sorted (effective_from, one_way_bps) pairs. The one-way cost covers half
    spread, slippage and market impact for the modelled size; it is charged on every unit of
    notional bought or sold. ``fixed_fee`` is in account currency and converted to wealth units
    via ``notional_capital`` (hypothetical — never inferred from a real account).
    """

    schedule: tuple[tuple[pd.Timestamp, float], ...] = ((pd.Timestamp("1900-01-01"), 0.0),)
    fixed_fee: float = 0.0
    notional_capital: float = 100_000.0
    min_trade_weight: float = 0.0

    def __post_init__(self) -> None:
        dates = [d for d, _ in self.schedule]
        if dates != sorted(dates):
            raise ValueError("cost schedule must be sorted by effective date")
        if any(b < 0 for _, b in self.schedule):
            raise ValueError("negative costs are not allowed")
        if self.notional_capital <= 0:
            raise ValueError("notional_capital must be positive")

    @classmethod
    def flat(cls, one_way_bps: float, **kw: float) -> CostModel:
        return cls(schedule=((pd.Timestamp("1900-01-01"), float(one_way_bps)),), **kw)

    @classmethod
    def from_config(cls, cfg: dict) -> CostModel:
        sched = tuple((pd.Timestamp(str(k)), float(v)) for k, v in cfg["one_way_bps_schedule"])
        return cls(
            schedule=sched,
            fixed_fee=float(cfg.get("fixed_fee", 0.0)),
            notional_capital=float(cfg.get("notional_capital", 100_000.0)),
            min_trade_weight=float(cfg.get("min_trade_weight", 0.0)),
        )

    def rate_at(self, date: pd.Timestamp) -> float:
        rate = 0.0
        for eff, bps in self.schedule:
            if date >= eff:
                rate = bps / 1e4
        return rate

    def rates_for(self, dates: pd.DatetimeIndex) -> np.ndarray:
        out = np.zeros(len(dates))
        for eff, bps in self.schedule:
            out[dates >= eff] = bps / 1e4
        return out

    def scaled(self, factor: float) -> CostModel:
        return CostModel(
            schedule=tuple((d, b * factor) for d, b in self.schedule),
            fixed_fee=self.fixed_fee * factor,
            notional_capital=self.notional_capital,
            min_trade_weight=self.min_trade_weight,
        )
