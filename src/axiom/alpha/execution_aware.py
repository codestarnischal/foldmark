"""EXP-0004: execution-aware action values (preregistered; the real-data run is blocked).

For one instrument at one decision time, score HOLD, BUY_NOW, BUY_WAIT (a limit order below the
reference price), TRIM and EXIT by the incremental value of the *filled* outcome relative to
holding. The value is a sum of named components, each of which can be switched off ("ablated")
to measure what it contributes:

  drift              expected log return over the horizon, from the forecast
  uncertainty        a haircut of `lam` standard errors of that forecast (conservative)
  fill_probability   a limit order may never fill (BUY_WAIT only)
  fill_timing        drift and carry missed before a limit fills (BUY_WAIT only)
  selection          E[return | the limit filled] - E[return]; negative = adverse selection
  entry_discount     the price improvement a filled limit order achieves
  spread, fees, fx, impact   entry costs, and the eventual exit's when `exit_cost_share` > 0
  carry              cash yield given up while invested (or earned after selling)
  settlement         drift missed while sale proceeds settle (T+1) before a funded buy
  risk               -(gamma/2) x change in portfolio variance over the invested period

Units: fractions of portfolio value over the horizon. All inputs are estimates available at the
decision time; `fill_stats` estimates the limit-order terms from past windows whose outcome was
complete before the decision (purged). Cash and weight limits are checked independently of the
scores (`feasible` and `reason`). A synthetic run demonstrates behaviour only; it is not
evidence of a market edge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import StrEnum

import numpy as np


class Action(StrEnum):
    HOLD = "HOLD"
    BUY_NOW = "BUY_NOW"
    BUY_WAIT = "BUY_WAIT"
    TRIM = "TRIM"
    EXIT = "EXIT"


COMPONENTS = (
    "drift",
    "uncertainty",
    "fill_probability",
    "fill_timing",
    "selection",
    "entry_discount",
    "spread",
    "fees",
    "fx",
    "impact",
    "carry",
    "settlement",
    "risk",
)


@dataclass(frozen=True)
class MarketState:
    """What is known at the decision time, in base-currency per-session units."""

    mu: float  # expected log return per session (forecast)
    mu_se: float  # standard error of mu
    sigma: float  # per-session volatility of log returns
    half_spread: float  # fraction of price
    fee: float = 0.0  # fraction of notional per order
    fx_cost: float = 0.0  # fraction per currency conversion (0 for base-currency instruments)
    impact: float = 0.0  # fraction, for an immediate order of this size
    cash_rate: float = 0.0  # cash yield per session
    cov_rest: float = 0.0  # per-session covariance with the rest of the portfolio
    fill_prob: float = 0.0  # P(limit fills within the window)
    fill_time: float = 0.0  # E[sessions until the fill | fill]
    selection: float = 0.0  # E[r over horizon | fill] - E[r over horizon]
    discount: float = 0.0  # E[log(reference / fill price) | fill]
    fill_samples: int = 0  # windows behind the fill estimates
    settlement_lag: int = 1  # sessions before sale proceeds are usable (T+1)


@dataclass(frozen=True)
class PolicyParams:
    horizon: int = 10
    wait_depth: float = 0.75  # limit placed wait_depth x sigma below the reference price
    wait_window: int = 3  # sessions the limit order stays open
    gamma: float = 2.0
    lam: float = 1.0
    exit_cost_share: float = 1.0
    threshold: float = 0.0
    trim_fraction: float = 0.5
    max_weight: float = 0.25
    min_trade: float = 0.005
    min_fill_samples: int = 100


@dataclass(frozen=True)
class ActionValue:
    action: Action
    delta_weight: float
    components: dict[str, float]
    value: float
    feasible: bool
    reason: str


def _ablate(
    s: MarketState, p: PolicyParams, off: frozenset[str]
) -> tuple[MarketState, PolicyParams]:
    unknown = off - set(COMPONENTS)
    if unknown:
        raise ValueError(f"unknown components {sorted(unknown)}")
    if "uncertainty" in off:
        p = replace(p, lam=0.0)
    if "risk" in off:
        p = replace(p, gamma=0.0)
    if "fill_probability" in off:
        s = replace(s, fill_prob=1.0)
    if "fill_timing" in off:
        s = replace(s, fill_time=0.0)
    if "selection" in off:
        s = replace(s, selection=0.0)
    if "entry_discount" in off:
        s = replace(s, discount=0.0)
    if "spread" in off:
        s = replace(s, half_spread=0.0)
    if "fees" in off:
        s = replace(s, fee=0.0)
    if "fx" in off:
        s = replace(s, fx_cost=0.0)
    if "impact" in off:
        s = replace(s, impact=0.0)
    if "carry" in off:
        s = replace(s, cash_rate=0.0)
    if "settlement" in off:
        s = replace(s, settlement_lag=0)
    if "drift" in off:
        s = replace(s, mu=0.0)
    return s, p


def _dvar(s: MarketState, w0: float, dw: float) -> float:
    return ((w0 + dw) ** 2 - w0**2) * s.sigma**2 + 2 * dw * s.cov_rest


def action_values(
    state: MarketState,
    *,
    w0: float,
    w_target: float,
    cash_weight: float,
    unsettled_cash: bool = False,
    params: PolicyParams | None = None,
    ablate: frozenset[str] = frozenset(),
) -> list[ActionValue]:
    p0 = params or PolicyParams()
    s, p = _ablate(state, p0, ablate)
    h = p.horizon
    out = [ActionValue(Action.HOLD, 0.0, dict.fromkeys(COMPONENTS, 0.0), 0.0, True, "no change")]

    # Independent feasibility: weight cap and cash (including the cost of entering).
    entry_cost = s.half_spread + s.fee + s.fx_cost + s.impact
    room = max(0.0, min(w_target, p.max_weight) - w0)
    dw_buy = min(room, cash_weight / (1 + entry_cost)) if cash_weight > 0 else 0.0
    buy_ok = dw_buy >= p.min_trade
    buy_reason = (
        "ok" if buy_ok else ("no cash" if cash_weight <= 0 else "below minimum trade or at target")
    )
    exit_share = p.exit_cost_share
    settle_wait = s.settlement_lag if unsettled_cash else 0

    # BUY_NOW: a marketable order at the next eligible event.
    dw = dw_buy
    c = dict.fromkeys(COMPONENTS, 0.0)
    c["drift"] = dw * s.mu * h
    c["uncertainty"] = -dw * p.lam * s.mu_se * h
    c["spread"] = -dw * s.half_spread * (1 + exit_share)
    c["fees"] = -dw * s.fee * (1 + exit_share)
    c["fx"] = -dw * s.fx_cost * (1 + exit_share)
    c["impact"] = -dw * s.impact * (1 + exit_share)
    c["carry"] = -dw * s.cash_rate * h
    c["settlement"] = -dw * s.mu * min(settle_wait, h)
    c["risk"] = -(p.gamma / 2) * _dvar(s, w0, dw) * h
    out.append(ActionValue(Action.BUY_NOW, dw, c, sum(c.values()), buy_ok, buy_reason))

    # BUY_WAIT: a limit order wait_depth x sigma below the reference, open wait_window sessions.
    pf = min(max(s.fill_prob, 0.0), 1.0)
    enough = s.fill_samples >= p.min_fill_samples or "fill_probability" in ablate
    wait_ok = buy_ok and enough
    tf = min(s.fill_time, h)
    c = dict.fromkeys(COMPONENTS, 0.0)
    full_drift = dw * s.mu * h
    c["drift"] = full_drift
    c["fill_probability"] = -(1 - pf) * full_drift
    c["selection"] = pf * dw * s.selection
    c["entry_discount"] = pf * dw * s.discount
    c["uncertainty"] = -pf * dw * p.lam * s.mu_se * h
    c["spread"] = (
        -pf * dw * s.half_spread * exit_share
    )  # passive entry pays no spread; the exit does
    c["fees"] = -pf * dw * s.fee * (1 + exit_share)
    c["fx"] = -pf * dw * s.fx_cost * (1 + exit_share)
    c["impact"] = -pf * dw * s.impact * exit_share
    # Carry, settlement and risk as if the limit filled at once; `fill_timing` then holds the
    # difference made by waiting `tf` sessions for the fill (cash earns meanwhile, no exposure,
    # and a T+1 settlement delay may already have passed). The horizon return itself is measured
    # from the decision-time reference, so the fill-conditional part is in `selection` and
    # `entry_discount` rather than in a drift correction.
    dvar = _dvar(s, w0, dw)
    lag = min(settle_wait, h)
    c["carry"] = -pf * dw * s.cash_rate * h
    c["settlement"] = -pf * dw * s.mu * lag
    c["risk"] = -(p.gamma / 2) * pf * dvar * h
    timed = (
        -pf * dw * s.cash_rate * (h - tf)
        - pf * dw * s.mu * max(0.0, lag - tf)
        - (p.gamma / 2) * pf * dvar * (h - tf)
    )
    c["fill_timing"] = timed - (c["carry"] + c["settlement"] + c["risk"])
    wait_reason = buy_reason if not buy_ok else ("ok" if enough else "too little fill history")
    out.append(ActionValue(Action.BUY_WAIT, dw, c, sum(c.values()), wait_ok, wait_reason))

    # TRIM and EXIT: marketable sells; value relative to holding the sold part.
    for action, frac in ((Action.TRIM, p.trim_fraction), (Action.EXIT, 1.0)):
        dw = -frac * w0
        ok = w0 > 0 and abs(dw) >= p.min_trade
        c = dict.fromkeys(COMPONENTS, 0.0)
        a = abs(dw)
        c["drift"] = dw * s.mu * h
        c["uncertainty"] = -a * p.lam * s.mu_se * h
        c["spread"] = -a * s.half_spread
        c["fees"] = -a * s.fee
        c["fx"] = -a * s.fx_cost
        c["impact"] = -a * s.impact
        c["carry"] = a * s.cash_rate * max(h - s.settlement_lag, 0)
        c["risk"] = -(p.gamma / 2) * _dvar(s, w0, dw) * h
        out.append(
            ActionValue(action, dw, c, sum(c.values()), ok, "ok" if ok else "nothing to sell")
        )
    return out


def choose(values: list[ActionValue], threshold: float = 0.0) -> ActionValue:
    """Best feasible action; HOLD unless something beats it by more than `threshold`."""
    hold = next(v for v in values if v.action is Action.HOLD)
    best = max(
        (v for v in values if v.feasible and v.action is not Action.HOLD),
        key=lambda v: v.value,
        default=None,
    )
    if best is None or best.value <= threshold:
        return hold
    return best


# -- estimating the limit-order terms from history --------------------------------------------


@dataclass(frozen=True)
class FillHistory:
    """Per-session outcomes of a hypothetical limit placed at each past close (NaN until the
    window and horizon are complete)."""

    filled: np.ndarray  # 1.0 / 0.0
    fill_time: np.ndarray  # sessions to fill (NaN if not filled)
    discount: np.ndarray  # log(close_s / fill price) when filled
    horizon_return: np.ndarray  # log(close_{s+h} / close_s)
    complete_at: np.ndarray  # first session index at which the outcome is known (s + h)


def ewma_sigma(log_returns: np.ndarray, lam: float = 0.94, warmup: int = 20) -> np.ndarray:
    """sigma[t] uses returns up to and including t (known at the close of t)."""
    n = len(log_returns)
    out = np.full(n, np.nan)
    if n <= warmup:
        return out
    var = float(np.var(log_returns[1 : warmup + 1]))
    for t in range(warmup + 1, n):
        var = lam * var + (1 - lam) * float(log_returns[t]) ** 2
        out[t] = math.sqrt(var)
    return out


def fill_history(
    open_: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    sigma: np.ndarray,
    params: PolicyParams,
    trade_through: float = 0.0002,
) -> FillHistory:
    """A buy limit at close_s x exp(-wait_depth x sigma_s) fills in session u (s < u <= s + window)
    only if that session's low trades *through* it by `trade_through` (a touch is not a fill:
    queue position is unknown), at min(limit, open_u)."""
    n = len(close)
    h, w = params.horizon, params.wait_window
    filled = np.full(n, np.nan)
    ftime = np.full(n, np.nan)
    disc = np.full(n, np.nan)
    hret = np.full(n, np.nan)
    complete = np.arange(n) + h
    for s in range(n - h):
        if not np.isfinite(sigma[s]):
            continue
        limit = close[s] * math.exp(-params.wait_depth * sigma[s])
        hret[s] = math.log(close[s + h] / close[s])
        filled[s] = 0.0
        for u in range(s + 1, s + w + 1):
            if low[u] <= limit * (1 - trade_through):
                price = min(limit, open_[u])
                filled[s], ftime[s], disc[s] = 1.0, float(u - s), math.log(close[s] / price)
                break
    return FillHistory(filled, ftime, disc, hret, complete)


def fill_stats(fh: FillHistory, t: int, lookback: int) -> tuple[float, float, float, float, int]:
    """(fill_prob, fill_time, selection, discount, samples) from windows complete by session t."""
    lo = max(0, t - lookback)
    idx = np.arange(lo, t + 1)
    idx = idx[(fh.complete_at[idx] <= t) & np.isfinite(fh.filled[idx])]
    if len(idx) == 0:
        return 0.0, 0.0, 0.0, 0.0, 0
    f = fh.filled[idx]
    r = fh.horizon_return[idx]
    n_fill = int(f.sum())
    p = (n_fill + 1) / (len(idx) + 2)  # Laplace smoothing
    if n_fill == 0:
        return p, 0.0, 0.0, 0.0, len(idx)
    m = f == 1.0
    return (
        p,
        float(np.nanmean(fh.fill_time[idx][m])),
        float(r[m].mean() - r.mean()),
        float(np.nanmean(fh.discount[idx][m])),
        len(idx),
    )
