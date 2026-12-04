"""Runner safety on SYNTHETIC data: preflight before the holdout access; forecast-kind end to end.

Regression tests for the pre-EXP-0003 audit (critical: the runner crashed after the ledger write).
"""

import copy
import shutil
import types

import numpy as np
import pandas as pd
import pytest
import yaml

from axiom.experiments import forecast_eval, runner
from axiom.experiments.governance import GovernanceError, Preregistration
from axiom.forecasting.models import h_period_labels
from axiom.paths import repo_root

from .test_forecast_eval_synthetic import garch_data

SHORT_PERIODS = {"pre_test": ["1965-01-01", "1979-12-31"], "test": ["1980-01-01", "2005-12-31"]}


def _sandbox(tmp_path, monkeypatch, spec, data):
    real = repo_root()
    (tmp_path / "configs").mkdir()
    (tmp_path / "research" / "preregistrations").mkdir(parents=True)
    for f in ["configs/research.yaml", "configs/risk.example.yaml"]:
        shutil.copy(real / f, tmp_path / f)
    (tmp_path / "research" / "preregistrations" / f"{spec['id']}.yaml").write_text(
        yaml.safe_dump(spec)
    )
    monkeypatch.setattr(runner, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(runner, "artifacts_dir", lambda: tmp_path / "artifacts")
    monkeypatch.setattr(runner, "check_code_root", lambda repo: None)
    monkeypatch.setattr(runner, "check_ledger_committed", lambda repo, rel: None)
    monkeypatch.setattr(
        runner,
        "load_preregistration",
        lambda path, repo, allow_dirty_code=False: (
            Preregistration(path, "0" * 64, spec, "deadbeef", "2026-01-01T00:00:00+00:00"),
            [],
        ),
    )
    monkeypatch.setattr(runner, "build_research_data", lambda *a, **k: data)
    monkeypatch.setattr(
        runner, "reporting_fx", lambda *a, **k: types.SimpleNamespace(snapshot_id="synthetic")
    )
    return tmp_path / "research" / "holdout_ledger.jsonl"


def _exp3_spec():
    spec = yaml.safe_load(
        (repo_root() / "research" / "preregistrations" / "EXP-0003.yaml").read_text()
    )
    spec = copy.deepcopy(spec)
    spec["periods"] = SHORT_PERIODS
    return spec


def test_forecast_kind_runs_end_to_end_and_writes_results(tmp_path, monkeypatch):
    ledger = _sandbox(tmp_path, monkeypatch, _exp3_spec(), garch_data(seed=0, T=12000))
    out = runner.run_experiment("EXP-0003")
    assert ledger.exists() and len(ledger.read_text().strip().splitlines()) == 1
    run_dir = tmp_path / "research" / "results" / "EXP-0003" / out["run_id"]
    res = __import__("json").loads((run_dir / "results.json").read_text())
    man = __import__("json").loads((run_dir / "manifest.json").read_text())
    assert man["seeds"]["bootstrap"] is None  # EXP-0003 has no bootstrap section
    assert man["ledger"]["prior_accesses"] == 0
    assert "period" in res["scores"]["test"]  # period metadata survives JSON export
    assert "F1_ewma_t" in (run_dir / "report.md").read_text()


def test_preflight_failure_records_no_holdout_access(tmp_path, monkeypatch):
    ledger = _sandbox(tmp_path, monkeypatch, _exp3_spec(), garch_data(seed=0, T=3000))

    def broken(spec, rd, *a, **k):
        raise KeyError("bootstrap")

    monkeypatch.setitem(runner.ANALYSES, "forecast_eval", broken)
    with pytest.raises(GovernanceError, match="no holdout access was recorded"):
        runner.run_experiment("EXP-0003")
    assert not ledger.exists()


def test_preflight_uses_synthetic_returns_on_real_calendar():
    data = garch_data(seed=1, T=500)
    data.market.returns.iloc[10, 0] = np.nan
    syn = runner.synthetic_like(data)
    assert syn.market.returns.index.equals(data.market.returns.index)
    assert np.isnan(syn.market.returns.iloc[10, 0])
    assert not np.allclose(
        np.nan_to_num(syn.market.returns.to_numpy()), np.nan_to_num(data.market.returns.to_numpy())
    )


def test_momentum_location_keeps_intercept():
    # y = 0.01 + β m + e with E[m] ≠ 0; μ_hist (expanding mean of y) already contains β·E[m].
    rng = np.random.default_rng(3)
    n, k, beta = 700, 5, 0.05
    m = rng.normal(0.08, 0.15, size=(n, k))
    y = 0.01 + beta * m + rng.normal(0, 0.02, size=(n, k))
    mu = np.full((n, k), np.nan)
    for i in range(1, n):
        mu[i] = y[:i].mean(axis=0)
    origins = np.arange(n) * 20
    a, b, _ = forecast_eval.fit_momentum_location(y, mu, m, origins, 20, 120, 13)
    ok = np.isfinite(b)
    err_fixed = (y - (mu + a[:, None] + b[:, None] * m))[ok]
    err_old = (y - (mu + b[:, None] * m))[ok]
    assert abs(err_fixed.mean()) < 0.001
    assert err_old.mean() < -0.003  # the pre-audit formula was biased by about −β·E[m]


def test_labels_nan_only_in_windows_containing_gap():
    x = np.random.default_rng(0).normal(size=(200, 2))
    x[50, 0] = np.nan
    y = h_period_labels(x, 5)
    assert np.isnan(y[45:50, 0]).all()
    assert np.isfinite(y[:45, 0]).all() and np.isfinite(y[50:195, 0]).all()
    assert np.isfinite(y[:195, 1]).all()
    assert np.allclose(y[60, 0], x[61:66, 0].sum())


def test_period_membership_requires_label_inside_period():
    spec = _exp3_spec()
    data = garch_data(seed=0, T=12000)
    res = forecast_eval.analyze(spec, data)
    dates = data.market.dates
    h = int(spec["horizon_sessions"])
    for name, per in SHORT_PERIODS.items():
        last_origin = pd.Timestamp(res["scores"][name]["period"]["end"])
        pos = dates.get_loc(last_origin)
        assert dates[pos + h] <= pd.Timestamp(per[1])
