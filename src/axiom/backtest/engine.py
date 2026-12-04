"""Daily portfolio simulator with structural leakage prevention.

Timeline for session t (all at the session close):
  1. Holdings carried from close t-1 earn the day-t return; cash earns the day-t cash return.
  2. Orders whose execution session is t are filled at the close-t value (net of costs).
  3. Strategies scheduled to decide at t see a *truncated* history ending at t and emit target
     weights, which the independent risk engine checks; approved targets execute at t + lag.

``execution_lag >= 1`` is enforced: a signal computed from the close of t cannot be traded at
that same close. Holdings drift with returns between rebalances (no constant-weight fiction).
Wealth is in units of the initial capital (1.0 = notional capital).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from axiom.backtest.costs import CostModel
from axiom.data.calendar import month_end_sessions
from axiom.risk.engine import RiskLimits, check_target_weights


class LookaheadError(RuntimeError):
    pass


class DataGapError(RuntimeError):
    """Held position has no return for a session: fail closed rather than guess."""


@dataclass(frozen=True)
class MarketData:
    returns: pd.DataFrame  # sessions x instruments, simple total returns (decimal)
    cash_returns: pd.Series  # simple return of the cash account per session (decimal)

    def __post_init__(self) -> None:
        if not isinstance(self.returns.index, pd.DatetimeIndex):
            raise TypeError("returns index must be a DatetimeIndex")
        if not self.returns.index.is_monotonic_increasing or self.returns.index.has_duplicates:
            raise ValueError("returns index must be strictly increasing")
        if not self.cash_returns.index.equals(self.returns.index):
            raise ValueError("cash_returns must share the returns index")
        if self.cash_returns.isna().any():
            raise ValueError("cash_returns must not contain NaN")

    @property
    def dates(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(self.returns.index)

    @property
    def instruments(self) -> list[str]:
        return [str(c) for c in self.returns.columns]

    def slice(self, start: str | pd.Timestamp | None, end: str | pd.Timestamp | None) -> MarketData:
        r = self.returns.loc[start:end]
        return MarketData(r, self.cash_returns.loc[r.index])


class HistoryView:
    """Read-only history up to and including the decision session ``pos``."""

    def __init__(
        self, data: MarketData, pos: int, month_end_pos: np.ndarray, log_returns: np.ndarray
    ) -> None:
        # No reference to the full dataset is retained: strategies can only reach rows <= pos.
        self._pos = pos
        # Copies (not views): ``.base`` must not expose rows after ``pos`` (audit finding).
        r = data.returns.to_numpy(dtype=float)[: pos + 1].copy()
        r.setflags(write=False)
        self.returns = r
        lr = np.array(log_returns[: pos + 1], copy=True)
        lr.setflags(write=False)
        self.log_returns = lr
        cash = data.cash_returns.to_numpy(dtype=float)[: pos + 1].copy()
        cash.setflags(write=False)
        self.cash_returns = cash
        me = np.array(month_end_pos[month_end_pos <= pos], copy=True)
        me.setflags(write=False)
        self.month_end_pos = me
        self.dates = data.dates[: pos + 1]
        self.instruments = tuple(data.instruments)

    @property
    def date(self) -> pd.Timestamp:
        return self.dates[-1]

    @property
    def is_month_end(self) -> bool:
        return len(self.month_end_pos) > 0 and self.month_end_pos[-1] == self._pos

    def fresh_mask(self) -> np.ndarray:
        """Instruments with an observed return at the decision session."""
        return np.isfinite(self.returns[-1])


class Strategy(ABC):
    name: str = "strategy"
    # If True, the engine stops asking for targets after the first *approved and filled* trade
    # (buy-and-hold). Kept in the engine so a vetoed first target is retried and instances are
    # reusable (audit finding).
    trade_once: bool = False

    @abstractmethod
    def target_weights(self, view: HistoryView) -> np.ndarray | None:
        """Return target weights (len = n instruments; cash = 1 - sum) or None to hold."""


@dataclass(frozen=True)
class BacktestConfig:
    cost_model: CostModel = field(default_factory=CostModel)
    execution_lag: int = 1
    schedule: str = "month_end"  # or "daily"
    first_decision: pd.Timestamp | None = None
    risk_limits: RiskLimits | None = None

    def __post_init__(self) -> None:
        if self.execution_lag < 1:
            raise LookaheadError("execution_lag must be >= 1 session for close-based signals")
        if self.schedule not in ("month_end", "daily"):
            raise ValueError(f"unknown schedule {self.schedule}")


@dataclass
class BacktestResult:
    name: str
    wealth: pd.Series  # end-of-session wealth (post-trade)
    returns: pd.Series  # daily net simple returns
    weights: pd.DataFrame  # end-of-session post-trade weights (instruments)
    cash_weight: pd.Series
    trade_log: pd.DataFrame  # one row per execution
    decision_log: pd.DataFrame  # one row per decision
    cost_fraction: pd.Series  # costs paid that session as fraction of pre-trade wealth
    turnover: pd.Series  # traded notional / pre-trade wealth (buys + sells)


def _rebalance(
    h: np.ndarray, c: float, w: np.ndarray, k: float, fee: float, min_trade: float
) -> tuple[np.ndarray, float, float, float]:
    """Trade holdings ``h`` (values) and cash ``c`` towards target weights ``w``.

    Solves V' = V - k * sum|w V' - h| - fee * n_trades by fixed-point iteration (a contraction
    since k * sum(w) < 1), so post-cost holdings equal the target weights of post-cost wealth.
    Returns (new holdings, new cash, cost, traded notional).
    """
    V = h.sum() + c
    if V <= 0:
        raise RuntimeError("non-positive wealth")
    Vp = V
    tgt = w * Vp
    mask = np.ones_like(w, dtype=bool)
    cost = 0.0
    for _ in range(200):
        tgt = w * Vp
        delta = tgt - h
        mask = np.abs(delta) > max(min_trade * V, 1e-15 * V)
        cost = k * np.abs(delta[mask]).sum() + fee * int(mask.sum())
        Vn = V - cost
        if abs(Vn - Vp) <= 1e-14 * V:
            Vp = Vn
            break
        Vp = Vn
    h_new = np.where(mask, w * Vp, h)
    traded = float(np.abs(h_new - h).sum())
    cost = k * traded + fee * int(mask.sum())
    c_new = V - cost - h_new.sum()
    if c_new < -1e-10 * V:
        raise RuntimeError(f"negative cash after rebalance ({c_new / V:.3e} of wealth)")
    return h_new, max(c_new, 0.0), cost, traded


def run_backtest(strategy: Strategy, data: MarketData, config: BacktestConfig) -> BacktestResult:
    dates = data.dates
    T, N = data.returns.shape
    R = data.returns.to_numpy(dtype=float)
    rf = data.cash_returns.to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        LR = np.log1p(R)
    me_pos = np.searchsorted(dates, month_end_sessions(dates))
    if config.schedule == "month_end":
        decision_pos = me_pos.copy()
    else:
        decision_pos = np.arange(T)
    if config.first_decision is not None:
        decision_pos = decision_pos[dates[decision_pos] >= config.first_decision]
    decision_set = set(int(p) for p in decision_pos)
    k_rates = config.cost_model.rates_for(dates)
    fee = config.cost_model.fixed_fee / config.cost_model.notional_capital
    min_trade = config.cost_model.min_trade_weight
    known = np.ones(N, dtype=bool)

    h = np.zeros(N)
    c = 1.0
    filled_once = False
    pending: dict[int, tuple[int, np.ndarray]] = {}
    wealth = np.empty(T)
    weights = np.zeros((T, N))
    cashw = np.empty(T)
    costs = np.zeros(T)
    turnover = np.zeros(T)
    trade_rows: list[dict] = []
    decision_rows: list[dict] = []

    for t in range(T):
        held = h != 0.0
        if np.any(held & ~np.isfinite(R[t])):
            bad = [data.instruments[i] for i in np.nonzero(held & ~np.isfinite(R[t]))[0]]
            raise DataGapError(f"{dates[t].date()}: missing return for held {bad}")
        h = np.where(held, h * (1.0 + np.nan_to_num(R[t])), 0.0)
        c = c * (1.0 + rf[t])
        V_pre = h.sum() + c
        if t in pending:
            dpos, w = pending.pop(t)
            h, c, cost, traded = _rebalance(h, c, w, k_rates[t], fee, min_trade)
            costs[t] = cost / V_pre
            turnover[t] = traded / V_pre
            filled_once = True
            trade_rows.append(
                {
                    "execution_date": dates[t],
                    "decision_date": dates[dpos],
                    "turnover": turnover[t],
                    "cost_fraction": costs[t],
                    "cost_rate": k_rates[t],
                }
            )
        V = h.sum() + c
        wealth[t] = V
        weights[t] = h / V
        cashw[t] = c / V
        if t in decision_set and not (strategy.trade_once and (filled_once or pending)):
            view = HistoryView(data, t, me_pos, LR)
            proposal = strategy.target_weights(view)
            if proposal is None:
                continue
            w = np.asarray(proposal, dtype=float)
            if w.shape != (N,):
                raise ValueError(f"{strategy.name}: target has shape {w.shape}, expected {(N,)}")
            chk = check_target_weights(
                w, config.risk_limits, data_fresh=view.fresh_mask(), known=known
            )
            exec_pos = t + config.execution_lag
            row = {
                "decision_date": dates[t],
                "risk_decision": str(chk.decision),
                "reasons": "|".join(str(r) for r in chk.reasons),
                "execution_date": dates[exec_pos] if exec_pos < T else pd.NaT,
                "n_positions": int((w > 1e-12).sum()),
                "gross": float(np.abs(w).sum()),
            }
            row.update({f"w:{name}": float(x) for name, x in zip(data.instruments, w, strict=True)})
            decision_rows.append(row)
            if chk.approved and exec_pos < T:
                pending[exec_pos] = (t, w)

    idx = dates
    wealth_s = pd.Series(wealth, index=idx, name=strategy.name)
    prev = np.r_[1.0, wealth[:-1]]
    rets = pd.Series(wealth / prev - 1.0, index=idx, name=strategy.name)
    return BacktestResult(
        name=strategy.name,
        wealth=wealth_s,
        returns=rets,
        weights=pd.DataFrame(weights, index=idx, columns=data.instruments),
        cash_weight=pd.Series(cashw, index=idx, name="cash"),
        trade_log=pd.DataFrame(trade_rows),
        decision_log=pd.DataFrame(decision_rows),
        cost_fraction=pd.Series(costs, index=idx, name="cost_fraction"),
        turnover=pd.Series(turnover, index=idx, name="turnover"),
    )
