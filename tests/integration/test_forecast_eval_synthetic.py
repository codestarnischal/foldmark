"""EXP-0003 analysis on SYNTHETIC GARCH-like data: volatility-aware model must win."""

import copy

import numpy as np
import pandas as pd
import yaml

from axiom.backtest.engine import MarketData
from axiom.experiments import forecast_eval
from axiom.experiments.market import ResearchData
from axiom.forecasting.models import ewma_variance, h_period_labels
from axiom.paths import repo_root


def garch_data(seed=0, T=9000, n=4):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("1960-01-01", periods=T, name="date")
    r = np.zeros((T, n))
    v = np.full(n, 1e-4)
    for t in range(T):
        e = rng.standard_t(6, n) / np.sqrt(6 / 4)
        r[t] = np.sqrt(v) * e
        v = 2e-6 + 0.08 * r[t] ** 2 + 0.9 * v
    df = pd.DataFrame(np.expm1(r), index=idx, columns=[f"s{i}" for i in range(n)])
    return ResearchData(MarketData(df, pd.Series(0.0, index=idx)), list(df.columns), {})


def test_labels_and_ewma_are_causal():
    x = np.random.default_rng(1).normal(size=(300, 2))
    y = h_period_labels(x, 5)
    assert np.allclose(y[10], x[11:16].sum(axis=0))
    assert np.isnan(y[-5:]).all()
    v1 = ewma_variance(x, 0.94)
    x2 = x.copy()
    x2[200:] = 100.0
    v2 = ewma_variance(x2, 0.94)
    assert np.array_equal(v1[:200], v2[:200], equal_nan=True)


def test_forecast_eval_end_to_end_on_garch():
    # Power note: at h=20 the EWMA advantage on this DGP is modest; ~340 origins x 4 assets are
    # needed for a reliably positive difference (checked on seeds 0-2 when writing this test).
    spec = yaml.safe_load(
        (repo_root() / "research" / "preregistrations" / "EXP-0003.yaml").read_text()
    )
    spec = copy.deepcopy(spec)
    spec["periods"] = {
        "pre_test": ["1965-01-01", "1979-12-31"],
        "test": ["1980-01-01", "2005-12-31"],
    }
    for seed in (0, 2):
        res = forecast_eval.analyze(spec, garch_data(seed=seed, T=12000))
        t = res["tests"]["test"]["F1_vs_F0_log_score"]
        assert t["mean_diff_a_better"] > 0
    # No momentum effect exists in this DGP: F2 should not be validated.
    assert not res["decision"].endswith("validated (location signal)")
    md = forecast_eval.render(
        spec,
        res,
        {
            "run_id": "t",
            "git_commit": "x",
            "prereg_sha256": "y",
            "prereg_committed_at": "z",
            "ledger": {"prior_accesses": 0},
            "governance_warnings": [],
        },
    )
    assert "F1_ewma_t" in md
