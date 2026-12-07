"""EXP-0004 execution-aware action values: decomposition, ablation, feasibility, purging, and the
known answers of four synthetic regimes. Synthetic results show behaviour, not a market edge."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from axiom.alpha.eap_synthetic import REGIMES, Costs, run, simulate, waiting_test
from axiom.alpha.execution_aware import (
    COMPONENTS,
    Action,
    MarketState,
    PolicyParams,
    action_values,
    choose,
    ewma_sigma,
    fill_history,
    fill_stats,
)

STATE = MarketState(
    mu=0.0006,
    mu_se=0.0002,
    sigma=0.01,
    half_spread=0.0005,
    fee=0.0001,
    fx_cost=0.0,
    impact=0.0001,
    cash_rate=0.0001,
    cov_rest=0.00002,
    fill_prob=0.6,
    fill_time=1.5,
    selection=-0.004,
    discount=0.0075,
    fill_samples=500,
)


def _get(vals: list, action: Action):  # type: ignore[no-untyped-def]
    return next(v for v in vals if v.action is action)


def test_value_is_the_sum_of_named_components() -> None:
    for w0 in (0.0, 0.1):
        for v in action_values(STATE, w0=w0, w_target=0.1, cash_weight=0.5):
            assert set(v.components) == set(COMPONENTS)
            assert v.value == pytest.approx(sum(v.components.values()), abs=1e-15)
    hold = _get(action_values(STATE, w0=0.0, w_target=0.1, cash_weight=0.5), Action.HOLD)
    assert hold.value == 0 and not any(hold.components.values())


def test_each_ablation_zeroes_its_component() -> None:
    for comp in COMPONENTS:
        vals = action_values(
            STATE,
            w0=0.05,
            w_target=0.15,
            cash_weight=0.5,
            unsettled_cash=True,
            ablate=frozenset({comp}),
        )
        for v in vals:
            assert v.components[comp] == pytest.approx(0.0, abs=1e-15), (comp, v.action)
    with pytest.raises(ValueError):
        action_values(STATE, w0=0, w_target=0.1, cash_weight=1, ablate=frozenset({"magic"}))


def test_costs_only_ever_lower_a_buy() -> None:
    full = _get(action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0), Action.BUY_NOW).value
    for comp in ("spread", "fees", "impact", "uncertainty", "risk", "carry"):
        ablated = _get(
            action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0, ablate=frozenset({comp})),
            Action.BUY_NOW,
        ).value
        assert ablated >= full, comp


def test_adverse_selection_lowers_waiting_and_favourable_selection_raises_it() -> None:
    def wait(sel: float) -> float:
        st = dataclasses.replace(STATE, selection=sel)
        return _get(action_values(st, w0=0.0, w_target=0.1, cash_weight=1.0), Action.BUY_WAIT).value

    assert wait(-0.004) < wait(0.0) < wait(0.002)


def test_independent_feasibility() -> None:
    vals = action_values(STATE, w0=0.0, w_target=0.1, cash_weight=0.0)
    assert (
        not _get(vals, Action.BUY_NOW).feasible and _get(vals, Action.BUY_NOW).reason == "no cash"
    )
    vals = action_values(STATE, w0=0.0, w_target=0.1, cash_weight=0.03)
    assert _get(vals, Action.BUY_NOW).delta_weight < 0.03  # cash covers the entry costs too
    vals = action_values(STATE, w0=0.25, w_target=0.40, cash_weight=1.0)  # at the weight cap
    assert not _get(vals, Action.BUY_NOW).feasible
    vals = action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0)
    assert not _get(vals, Action.TRIM).feasible and not _get(vals, Action.EXIT).feasible
    thin = dataclasses.replace(STATE, fill_samples=10)
    w = _get(action_values(thin, w0=0.0, w_target=0.1, cash_weight=1.0), Action.BUY_WAIT)
    assert not w.feasible and w.reason == "too little fill history"


def test_negative_forecast_favours_selling_and_threshold_abstains() -> None:
    bear = dataclasses.replace(STATE, mu=-0.002, mu_se=0.0001)
    best = choose(action_values(bear, w0=0.2, w_target=0.2, cash_weight=0.0))
    assert best.action in (Action.TRIM, Action.EXIT)
    weak = dataclasses.replace(STATE, mu=0.00005)
    assert choose(action_values(weak, w0=0.0, w_target=0.1, cash_weight=1.0)).action is Action.HOLD
    vals = action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0)
    assert choose(vals, threshold=1.0).action is Action.HOLD


def test_unsettled_cash_costs_a_buy_now_but_not_a_slow_limit() -> None:
    settled = _get(action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0), Action.BUY_NOW)
    unsettled = _get(
        action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0, unsettled_cash=True),
        Action.BUY_NOW,
    )
    assert unsettled.components["settlement"] < 0 and settled.components["settlement"] == 0
    wait = _get(
        action_values(STATE, w0=0.0, w_target=0.1, cash_weight=1.0, unsettled_cash=True),
        Action.BUY_WAIT,
    )
    # The expected fill takes 1.5 sessions, longer than T+1: waiting absorbs the settlement delay.
    assert (
        wait.components["settlement"] + wait.components["fill_timing"]
        > unsettled.components["settlement"] * 0.6
    )


def test_fill_statistics_use_only_completed_windows() -> None:
    m = simulate(REGIMES["drift"], 3000, seed=5)
    p = PolicyParams()
    logr = np.diff(np.log(m.close), prepend=math.log(m.close[0]))
    sig = ewma_sigma(logr)
    t = 2000
    before = fill_stats(fill_history(m.open, m.low, m.close, sig, p), t, 1000)
    low2, close2, open2 = m.low.copy(), m.close.copy(), m.open.copy()
    low2[t + 1 :] *= 0.5  # wreck everything after the decision
    close2[t + 1 :] *= 0.5
    open2[t + 1 :] *= 0.5
    after = fill_stats(fill_history(open2, low2, close2, sig, p), t, 1000)
    assert before == after
    assert before[4] > 900  # windows complete by t, within the lookback


@pytest.fixture(scope="module")
def results() -> dict[str, dict]:
    ab = (frozenset({"selection"}), frozenset({"uncertainty"}))
    return {
        "martingale": run(REGIMES["martingale"], forecast="estimated", ablations=ab),
        "drift": run(REGIMES["drift"], forecast="oracle", ablations=ab),
        "mean_reversion": run(REGIMES["mean_reversion"], forecast="oracle", ablations=ab),
        "momentum": run(REGIMES["momentum"], forecast="oracle", ablations=ab),
    }


def _mean(res: dict, name: str) -> float:
    return float(np.mean(res[name].realized))


def _share(res: dict, name: str, action: Action) -> float:
    acts = res[name].actions
    return acts.count(action.value) / len(acts)


def test_martingale_abstains_where_naive_rules_lose(results: dict) -> None:
    r = results["martingale"]
    assert _share(r, "eap", Action.HOLD) >= 0.95
    assert _mean(r, "eap") >= _mean(r, "market") and _mean(r, "eap") >= _mean(r, "limit_always")
    assert _mean(r, "market") < 0 and _mean(r, "limit_always") < 0


def test_drift_waiting_is_not_preferable(results: dict) -> None:
    r = results["drift"]
    w = waiting_test(r)
    assert w["mean_bps"] < -3 * w["se_bps"]
    assert _share(r, "eap", Action.BUY_NOW) >= 0.9
    assert _mean(r, "eap") > _mean(r, "limit_always")


def test_mean_reversion_waiting_pays_and_the_policy_waits(results: dict) -> None:
    r = results["mean_reversion"]
    w = waiting_test(r)
    assert w["mean_bps"] > 1.5 * w["se_bps"]
    assert _share(r, "eap", Action.BUY_WAIT) >= 0.9
    assert _mean(r, "eap") > _mean(r, "market")


def test_momentum_adverse_selection_is_what_stops_waiting(results: dict) -> None:
    r = results["momentum"]
    assert _share(r, "eap", Action.BUY_NOW) >= 0.9
    assert _share(r, "eap-selection", Action.BUY_WAIT) >= 0.9
    assert _mean(r, "eap") > _mean(r, "eap-selection")


def test_synthetic_runs_are_reproducible() -> None:
    a = run(REGIMES["momentum"], n=3000, warmup=1200, forecast="estimated", costs=Costs())
    b = run(REGIMES["momentum"], n=3000, warmup=1200, forecast="estimated", costs=Costs())
    assert a["eap"].realized == b["eap"].realized and a["eap"].actions == b["eap"].actions
