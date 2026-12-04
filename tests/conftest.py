"""Shared SYNTHETIC fixtures. Nothing in tests/ is real market data unless marked realdata."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from axiom.backtest.engine import MarketData
from axiom.risk.engine import RiskLimits


def bdays(start: str, n: int) -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=n, name="date")


def make_data(
    returns: np.ndarray,
    start: str = "2000-01-03",
    cash: float = 0.0,
    names: list[str] | None = None,
) -> MarketData:
    """SYNTHETIC market data with business-day sessions."""
    returns = np.atleast_2d(np.asarray(returns, dtype=float))
    if returns.shape[0] == 1 and returns.shape[1] > 1 and names is None:
        returns = returns.T
    idx = bdays(start, returns.shape[0])
    names = names or [f"a{i}" for i in range(returns.shape[1])]
    df = pd.DataFrame(returns, index=idx, columns=names)
    return MarketData(df, pd.Series(cash, index=idx))


@pytest.fixture
def limits() -> RiskLimits:
    return RiskLimits(version="test", mode="research", max_position_weight=1.0, max_positions=100)


@pytest.fixture
def rng() -> np.random.Generator:
    return np.random.default_rng(12345)
