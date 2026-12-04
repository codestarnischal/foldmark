"""Baseline allocation rules. Each rule only sees a truncated ``HistoryView``.

All rules are long-only, fully funded and unlevered; cash is the residual weight.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from axiom.backtest.engine import HistoryView, Strategy
from axiom.features.returns import trailing_return


def _select_columns(view: HistoryView, universe: Sequence[str] | None) -> np.ndarray:
    if universe is None:
        return np.ones(len(view.instruments), dtype=bool)
    u = set(universe)
    missing = u - set(view.instruments)
    if missing:
        raise KeyError(f"universe instruments not in data: {sorted(missing)}")
    return np.array([i in u for i in view.instruments])


def top_k_equal_weight(signal: np.ndarray, eligible: np.ndarray, k: int) -> np.ndarray | None:
    """Equal-weight the k highest finite signals among eligible instruments.

    Ties are broken deterministically by instrument order (stable sort). Returns None if fewer
    than k instruments have a valid signal (fail closed: no trade).
    """
    s = np.where(eligible & np.isfinite(signal), signal, -np.inf)
    if int(np.isfinite(s).sum()) < k:
        return None
    order = np.argsort(-s, kind="stable")
    w = np.zeros_like(s, dtype=float)
    w[order[:k]] = 1.0 / k
    return w


class CashOnly(Strategy):
    def __init__(self, name: str = "cash") -> None:
        self.name = name

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        return np.zeros(len(view.instruments))


class BuyAndHold(Strategy):
    """Buy the target weights once and never rebalance (weights drift).

    Stateless: the engine stops requesting targets after the first approved fill
    (``trade_once``), so a vetoed first attempt is retried at the next decision.
    """

    trade_once = True

    def __init__(self, weights: dict[str, float], name: str = "buy_and_hold") -> None:
        self.name = name
        self._weights = dict(weights)

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        w = np.array([self._weights.get(i, 0.0) for i in view.instruments], dtype=float)
        if not np.all(view.fresh_mask()[w > 0]):
            return None
        return w


class EqualWeight(Strategy):
    """Rebalance to 1/N across eligible instruments with data at the decision session."""

    def __init__(self, universe: Sequence[str] | None = None, name: str = "equal_weight") -> None:
        self.name = name
        self.universe = universe

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        elig = _select_columns(view, self.universe) & view.fresh_mask()
        if not elig.any():
            return None
        return elig / elig.sum()


class CrossSectionalMomentum(Strategy):
    """Hold the top-k instruments ranked by trailing L-month return skipping ``skip`` months."""

    def __init__(
        self,
        lookback_months: int,
        skip_months: int,
        top_k: int,
        universe: Sequence[str] | None = None,
        name: str | None = None,
    ) -> None:
        self.lookback_months = lookback_months
        self.skip_months = skip_months
        self.top_k = top_k
        self.universe = universe
        self.name = name or f"xsmom_L{lookback_months}_S{skip_months}_K{top_k}"

    def signal(self, view: HistoryView) -> np.ndarray:
        return trailing_return(
            view.log_returns, view.month_end_pos, self.lookback_months, self.skip_months
        )

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        elig = _select_columns(view, self.universe) & view.fresh_mask()
        return top_k_equal_weight(self.signal(view), elig, self.top_k)


class HistoricalMeanRanking(Strategy):
    """Naive baseline signal: rank by expanding-window mean monthly log return."""

    def __init__(
        self,
        top_k: int,
        min_months: int = 60,
        universe: Sequence[str] | None = None,
        name: str | None = None,
    ) -> None:
        self.top_k = top_k
        self.min_months = min_months
        self.universe = universe
        self.name = name or f"histmean_K{top_k}"

    def signal(self, view: HistoryView) -> np.ndarray:
        me = view.month_end_pos
        if len(me) - 1 < self.min_months:
            return np.full(len(view.instruments), np.nan)
        lr = view.log_returns[me[0] + 1 :]
        n_months = len(me) - 1
        with np.errstate(invalid="ignore"):
            total = np.where(np.isnan(lr).any(axis=0), np.nan, lr.sum(axis=0))
        return total / n_months

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        elig = _select_columns(view, self.universe) & view.fresh_mask()
        return top_k_equal_weight(self.signal(view), elig, self.top_k)


class TrendFilter(Strategy):
    """Hold ``asset`` if its trailing L-month total return exceeds cash's, else hold cash."""

    def __init__(self, asset: str, lookback_months: int = 12, name: str | None = None) -> None:
        self.asset = asset
        self.lookback_months = lookback_months
        self.name = name or f"trend_{asset}_L{lookback_months}"

    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        j = list(view.instruments).index(self.asset)
        me = view.month_end_pos
        if len(me) - 1 < self.lookback_months:
            return None
        asset_ret = trailing_return(view.log_returns[:, [j]], me, self.lookback_months, 0)[0]
        cash_lr = np.log1p(view.cash_returns)[:, None]
        cash_ret = trailing_return(cash_lr, me, self.lookback_months, 0)[0]
        if not (np.isfinite(asset_ret) and np.isfinite(cash_ret)):
            return None
        w = np.zeros(len(view.instruments))
        if asset_ret > cash_ret:
            w[j] = 1.0
        return w
