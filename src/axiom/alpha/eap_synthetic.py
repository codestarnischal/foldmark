"""Synthetic known-answer markets for EXP-0004 (behaviour checks, not market evidence).

Four regimes with daily OHLC built from an intraday bridge:

  martingale      no drift: no action should be worth its cost
  drift           a steady positive drift: buying now should beat waiting for a dip
  mean_reversion  dips revert within days: a filled limit order below the close should pay
  momentum        down days continue: dips are adversely selected, so waiting should lose

Each decision is evaluated on the simulated future: a market order fills at the next session's
open plus the half-spread (the next eligible event, never the decision's own close); a limit order
fills only if a later session trades through it, at min(limit, open).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from axiom.alpha.execution_aware import (
    Action,
    ActionValue,
    MarketState,
    PolicyParams,
    action_values,
    choose,
    ewma_sigma,
    fill_history,
    fill_stats,
)


@dataclass(frozen=True)
class Regime:
    name: str
    kind: str  # rw | ou | ar
    mu: float  # drift per session (log)
    sigma: float = 0.01
    kappa: float = 0.0  # OU reversion speed
    phi: float = 0.0  # AR(1) coefficient of daily returns


REGIMES: dict[str, Regime] = {
    "martingale": Regime("martingale", "rw", 0.0),
    "drift": Regime("drift", "rw", 0.0008),
    "mean_reversion": Regime("mean_reversion", "ou", 0.0004, kappa=0.35),
    "momentum": Regime("momentum", "ar", 0.0004, phi=0.3),
}


@dataclass(frozen=True)
class Market:
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    true_mu: float


def simulate(regime: Regime, n: int, seed: int, steps: int = 16) -> Market:
    rng = np.random.default_rng(seed)
    eps = rng.standard_normal(n)
    r = np.zeros(n)
    if regime.kind == "rw":
        r = regime.mu + regime.sigma * eps
    elif regime.kind == "ou":
        y = 0.0
        for t in range(n):
            y_new = (1 - regime.kappa) * y + regime.sigma * eps[t]
            r[t] = regime.mu + y_new - y
            y = y_new
    elif regime.kind == "ar":
        prev = 0.0
        scale = regime.sigma * math.sqrt(1 - regime.phi**2)
        for t in range(n):
            r[t] = regime.mu + regime.phi * prev + scale * eps[t]
            prev = r[t] - regime.mu
    else:  # pragma: no cover
        raise ValueError(regime.kind)
    r[0] = 0.0
    log_close = np.cumsum(r) + math.log(100.0)
    close = np.exp(log_close)
    open_ = np.empty(n)
    high = np.empty(n)
    low = np.empty(n)
    open_[0] = high[0] = low[0] = close[0]
    z = rng.standard_normal((n, steps)) * regime.sigma / math.sqrt(steps)
    frac = np.arange(1, steps + 1) / steps
    for t in range(1, n):
        walk = np.cumsum(z[t])
        path = (
            walk - frac * walk[-1] + frac * r[t]
        )  # a bridge from the previous close to this close
        base = close[t - 1]
        open_[t] = base * math.exp(path[0])
        low[t] = base * math.exp(min(path.min(), 0.0 if steps == 1 else path.min()))
        high[t] = base * math.exp(path.max())
    low = np.minimum(low, np.minimum(open_, close))
    high = np.maximum(high, np.maximum(open_, close))
    return Market(open_, high, low, close, regime.mu)


@dataclass(frozen=True)
class Costs:
    half_spread: float = 0.0005
    fee: float = 0.0
    cash_rate: float = 0.0001  # per session (about 2.5% a year)
    trade_through: float = 0.0002


@dataclass(frozen=True)
class Summary:
    policy: str
    decisions: int
    mean_bps: float
    ci_lo_bps: float
    ci_hi_bps: float
    shares: dict[str, float]


@dataclass
class PolicyResult:
    name: str
    realized: list[float] = field(default_factory=list)
    expected: list[float] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)

    def summary(self, seed: int = 7, n_boot: int = 2000) -> Summary:
        x = np.asarray(self.realized)
        rng = np.random.default_rng(seed)
        boot = (
            rng.choice(x, size=(n_boot, len(x)), replace=True).mean(axis=1)
            if len(x)
            else np.zeros(1)
        )
        shares = {a.value: self.actions.count(a.value) / max(len(self.actions), 1) for a in Action}
        return Summary(
            policy=self.name,
            decisions=len(x),
            mean_bps=float(x.mean() * 1e4) if len(x) else 0.0,
            ci_lo_bps=float(np.quantile(boot, 0.025) * 1e4),
            ci_hi_bps=float(np.quantile(boot, 0.975) * 1e4),
            shares=shares,
        )


Policy = Callable[[list[ActionValue]], ActionValue]


def _by(values: list[ActionValue], action: Action) -> ActionValue:
    return next(v for v in values if v.action is action)


def baseline_policies(costs: Costs, params: PolicyParams) -> dict[str, Policy]:
    """Simple rules on the same forecasts: never trade; market order when the forecast drift beats
    the round-trip spread; the same with a stricter entry band (buy/hold spread); and always use
    the limit order when the drift is positive (naive patience)."""
    rt = 2 * (costs.half_spread + costs.fee)

    def drift(values: list[ActionValue]) -> float:
        v = _by(values, Action.BUY_NOW)
        return v.components["drift"] / v.delta_weight if v.delta_weight else 0.0

    def hold(values: list[ActionValue]) -> ActionValue:
        return _by(values, Action.HOLD)

    def market(values: list[ActionValue]) -> ActionValue:
        b = _by(values, Action.BUY_NOW)
        return b if b.feasible and drift(values) > rt else hold(values)

    def band(values: list[ActionValue]) -> ActionValue:
        b = _by(values, Action.BUY_NOW)
        return b if b.feasible and drift(values) > 2 * rt else hold(values)

    def limit_always(values: list[ActionValue]) -> ActionValue:
        w = _by(values, Action.BUY_WAIT)
        b = _by(values, Action.BUY_NOW)
        return w if b.feasible and drift(values) > 0 else hold(values)

    return {"hold": hold, "market": market, "band": band, "limit_always": limit_always}


def realized_value(
    m: Market, t: int, av: ActionValue, sigma_t: float, costs: Costs, params: PolicyParams
) -> float:
    h = params.horizon
    dw = av.delta_weight
    hs, fee, rate = costs.half_spread, costs.fee, costs.cash_rate
    share = params.exit_cost_share
    exit_net = m.close[t + h] * (1 - (hs + fee) * share)
    if av.action is Action.HOLD or dw == 0:
        return 0.0
    if av.action is Action.BUY_NOW:
        entry = m.open[t + 1] * (1 + hs + fee)
        return dw * (exit_net / entry - 1) - dw * rate * h
    if av.action is Action.BUY_WAIT:
        limit = m.close[t] * math.exp(-params.wait_depth * sigma_t)
        for u in range(t + 1, t + params.wait_window + 1):
            if m.low[u] <= limit * (1 - costs.trade_through):
                entry = min(limit, m.open[u]) * (1 + fee)
                return dw * (exit_net / entry - 1) - dw * rate * (h - (u - t))
        return 0.0
    # TRIM / EXIT: sell |dw| at the next open; compare with holding it to the horizon.
    a = -dw
    sale = m.open[t + 1] * (1 - hs - fee) / m.close[t]
    return a * (sale * (1 + rate * max(h - 1, 0)) - m.close[t + h] / m.close[t])


def run(
    regime: Regime,
    *,
    seed: int = 11,
    n: int = 12000,
    params: PolicyParams | None = None,
    costs: Costs | None = None,
    forecast: str = "oracle",
    w0: float = 0.0,
    w_target: float = 0.10,
    warmup: int = 1200,
    lookback: int = 1000,
    ablations: tuple[frozenset[str], ...] = (),
) -> dict[str, PolicyResult]:
    p = params or PolicyParams()
    c = costs or Costs()
    m = simulate(regime, n, seed)
    logr = np.diff(np.log(m.close), prepend=math.log(m.close[0]))
    sigma = ewma_sigma(logr)
    fh = fill_history(m.open, m.low, m.close, sigma, p, c.trade_through)
    results: dict[str, PolicyResult] = {"eap": PolicyResult("eap")}
    for ab in ablations:
        results["eap-" + "+".join(sorted(ab))] = PolicyResult("eap-" + "+".join(sorted(ab)))
    base = baseline_policies(c, p)
    for name in base:
        results[name] = PolicyResult(name)
    csum = np.cumsum(logr)
    csq = np.cumsum(logr**2)
    for t in range(warmup, n - p.horizon - 1, p.horizon):
        if forecast == "oracle":
            mu, se = m.true_mu, 0.0
        else:  # expanding mean of daily log returns up to t, with its standard error
            k = t
            mu = float(csum[t] / k)
            var = max(float(csq[t] / k - mu * mu), 1e-12)
            se = math.sqrt(var / k)
        pf, ft, sel, disc, ns = fill_stats(fh, t, lookback)
        state = MarketState(
            mu=mu,
            mu_se=se,
            sigma=float(sigma[t]),
            half_spread=c.half_spread,
            fee=c.fee,
            cash_rate=c.cash_rate,
            fill_prob=pf,
            fill_time=ft,
            selection=sel,
            discount=disc,
            fill_samples=ns,
        )
        variants: list[tuple[str, frozenset[str]]] = [("eap", frozenset())]
        variants += [("eap-" + "+".join(sorted(ab)), ab) for ab in ablations]
        for name, ab in variants:
            vals = action_values(
                state, w0=w0, w_target=w_target, cash_weight=1.0, params=p, ablate=ab
            )
            # Ablations change what the policy believes; outcomes are always simulated in full.
            chosen = choose(vals, p.threshold)
            r = results[name]
            r.actions.append(chosen.action.value)
            r.expected.append(chosen.value)
            r.realized.append(realized_value(m, t, chosen, float(sigma[t]), c, p))
        full = action_values(state, w0=w0, w_target=w_target, cash_weight=1.0, params=p)
        for name, pol in base.items():
            chosen = pol(full)
            r = results[name]
            r.actions.append(chosen.action.value)
            r.expected.append(chosen.value)
            r.realized.append(realized_value(m, t, chosen, float(sigma[t]), c, p))
    return results


def waiting_test(results: dict[str, PolicyResult]) -> dict[str, float]:
    """Paired difference limit_always - market on the decisions where both acted."""
    a, b = results["limit_always"], results["market"]
    d = [
        x - y
        for x, y, ax, bx in zip(a.realized, b.realized, a.actions, b.actions, strict=True)
        if ax == Action.BUY_WAIT.value and bx == Action.BUY_NOW.value
    ]
    if not d:
        return {"pairs": 0, "mean_bps": 0.0, "se_bps": 0.0}
    arr = np.asarray(d)
    return {
        "pairs": len(d),
        "mean_bps": float(arr.mean() * 1e4),
        "se_bps": float(arr.std(ddof=1) / math.sqrt(len(d)) * 1e4) if len(d) > 1 else 0.0,
    }
