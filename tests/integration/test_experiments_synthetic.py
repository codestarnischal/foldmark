"""End-to-end experiment analyses on SYNTHETIC data (never real market data).

Uses the real preregistration structure with periods/bootstrap sizes overridden for speed.
"""

import copy
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from axiom.backtest.engine import MarketData
from axiom.experiments import trend, xs_momentum
from axiom.experiments.governance import GovernanceError, HoldoutLedger, load_preregistration
from axiom.experiments.market import MARKET_ID, ReportingFX, ResearchData, to_cad
from axiom.experiments.report import render
from axiom.paths import repo_root
from axiom.risk.engine import RiskLimits

LIMITS = RiskLimits(version="test", mode="research", max_position_weight=1.0, max_positions=50)


def synthetic_research_data(
    seed: int = 0, n_ind: int = 6, persistent_winner: bool = True
) -> ResearchData:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2000-01-03", "2007-12-31", name="date")
    T = len(idx)
    mu = np.linspace(-0.0002, 0.0006, n_ind) if persistent_winner else np.zeros(n_ind)
    R = rng.normal(mu, 0.012, size=(T, n_ind))
    cols = [f"syn.ind.{i}" for i in range(n_ind)]
    df = pd.DataFrame(R, index=idx, columns=cols)
    df[MARKET_ID] = df.mean(axis=1)
    md = MarketData(df, pd.Series(0.0001, index=idx, name="cash"))
    return ResearchData(
        md, cols, {"synthetic": {"snapshot_id": "0" * 64, "dataset_version": "SYNTHETIC"}}
    )


def synthetic_fx(rd: ResearchData) -> ReportingFX:
    rng = np.random.default_rng(9)
    rate = pd.Series(
        1.3 * np.exp(np.cumsum(rng.normal(0, 0.003, len(rd.market.dates)))), index=rd.market.dates
    )
    return ReportingFX(rate, 0, "f" * 64)


def load_spec(exp: str, periods: dict) -> dict:
    spec = yaml.safe_load(
        (repo_root() / "research" / "preregistrations" / f"{exp}.yaml").read_text()
    )
    spec = copy.deepcopy(spec)
    spec["periods"] = periods
    spec["execution"]["first_decision"] = "2000-01-01"
    spec["statistics"]["bootstrap"]["n_boot"] = 199
    return spec


def test_xs_momentum_analysis_end_to_end():
    rd = synthetic_research_data()
    spec = load_spec(
        "EXP-0001",
        {
            "pre_publication": ["2001-03-01", "2003-12-31"],
            "post_publication": ["2004-01-01", "2007-12-31"],
            "cad_reporting": ["2004-01-01", "2007-12-31"],
        },
    )
    spec["naive_signal_baseline"]["min_months"] = 12
    spec["costs"]["break_even_search_bps"] = [0.0, 500.0]
    res = xs_momentum.analyze(spec, rd, LIMITS, synthetic_fx(rd))
    assert set(res["criteria"]) == {"A1", "A2", "A3", "A4", "A5", "A6"}
    assert res["decision"] in {"candidate for paper", "retain for research", "reject"}
    # With persistent cross-sectional drift differences, momentum should beat equal weight.
    assert res["family"]["primary"]["post_pub"]["ann_active_log_growth"] > 0
    assert (
        res["cost_stress"]["x0.0"]["post_pub_active"]
        >= res["cost_stress"]["x5.0"]["post_pub_active"]
    )
    assert res["break_even_one_way_bps_post_pub"] > 0
    assert res["tests"]["ic"]["post_publication"]["n_months"] > 30
    manifest = {
        "run_id": "test",
        "git_commit": "x",
        "prereg_sha256": "y",
        "prereg_committed_at": "z",
        "data": rd.provenance,
        "ledger": {"prior_accesses": 0, "prereg_changed_since_first_access": False},
        "governance_warnings": [],
    }
    md = render(spec, res, manifest)
    assert "Decision" in md and "A1" in md


def test_xs_momentum_null_data_is_not_a_candidate():
    rd = synthetic_research_data(seed=3, persistent_winner=False)
    spec = load_spec(
        "EXP-0001",
        {
            "pre_publication": ["2001-03-01", "2003-12-31"],
            "post_publication": ["2004-01-01", "2007-12-31"],
            "cad_reporting": ["2004-01-01", "2007-12-31"],
        },
    )
    spec["naive_signal_baseline"]["min_months"] = 12
    spec["costs"]["break_even_search_bps"] = [0.0, 500.0]
    res = xs_momentum.analyze(spec, rd, LIMITS, None)
    assert res["decision"] != "candidate for paper"


def test_trend_analysis_end_to_end():
    rd = synthetic_research_data(seed=5)
    rd2 = ResearchData(
        MarketData(rd.market.returns[[MARKET_ID]], rd.market.cash_returns), [], rd.provenance
    )
    spec = load_spec(
        "EXP-0002",
        {
            "pre_publication": ["2001-03-01", "2003-12-31"],
            "post_publication": ["2004-01-01", "2007-12-31"],
            "cad_reporting": ["2004-01-01", "2007-12-31"],
        },
    )
    res = trend.analyze(spec, rd2, LIMITS, synthetic_fx(rd))
    assert set(res["criteria"]) == {"B1", "B2", "B3", "B4", "B5"}
    for v in res["family"].values():
        assert 0 <= v["post_pub_avg_exposure"] <= 1


def test_to_cad_conversion_exact():
    idx = pd.bdate_range("2020-01-01", periods=3)
    r = pd.Series([0.0, 0.10, 0.0], index=idx)
    fx = pd.Series([1.30, 1.30, 1.43], index=idx)
    out = to_cad(r, fx)
    assert out.iloc[0] == pytest.approx(0.10)
    assert out.iloc[1] == pytest.approx(0.10)
    with pytest.raises(ValueError):
        to_cad(r, fx.iloc[:2])


def _git(cwd: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True)


def test_governance_requires_committed_preregistration(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    pre = tmp_path / "EXP-9999.yaml"
    pre.write_text("id: EXP-9999\n")
    with pytest.raises(GovernanceError):
        load_preregistration(pre, tmp_path)  # untracked
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "prereg")
    p, warn = load_preregistration(pre, tmp_path)
    assert p.spec["id"] == "EXP-9999" and warn == []
    pre.write_text("id: EXP-9999\nchanged: true\n")
    with pytest.raises(GovernanceError):
        load_preregistration(pre, tmp_path)  # modified after commit
    _git(tmp_path, "checkout", "--", "EXP-9999.yaml")
    (tmp_path / "src" / "a.py").write_text("x = 2\n")
    with pytest.raises(GovernanceError):
        load_preregistration(pre, tmp_path)  # dirty code
    _p, warn = load_preregistration(pre, tmp_path, allow_dirty_code=True)
    assert warn and warn[0].startswith("CODE_DIRTY")


def test_holdout_ledger_counts_accesses_and_cross_experiment_overlap(tmp_path):
    led = HoldoutLedger(tmp_path / "ledger.jsonl")
    per = {"post": ["1999-01-01", "2026-09-30"]}
    e1 = led.record(
        experiment_id="E",
        run_id="1",
        prereg_sha256="a",
        git_commit="c",
        periods=per,
        primary_test_period="post",
        datasets=["d1"],
    )
    e2 = led.record(
        experiment_id="E",
        run_id="2",
        prereg_sha256="b",
        git_commit="c",
        periods=per,
        primary_test_period="post",
        datasets=["d1"],
    )
    assert e1["prior_accesses"] == 0 and e2["prior_accesses"] == 1
    assert e2["prereg_changed_since_first_access"] is True
    # A clone under a new id touching the same data/period is flagged.
    e3 = led.record(
        experiment_id="E-clone",
        run_id="3",
        prereg_sha256="a",
        git_commit="c",
        periods={"post": ["2007-01-01", "2026-09-30"]},
        primary_test_period="post",
        datasets=["d1", "d2"],
    )
    assert {o["experiment_id"] for o in e3["overlapping_prior_accesses_by_other_experiments"]} == {
        "E"
    }
    e4 = led.record(
        experiment_id="F",
        run_id="4",
        prereg_sha256="a",
        git_commit="c",
        periods={"post": ["1950-01-01", "1960-12-31"]},
        primary_test_period="post",
        datasets=["d1"],
    )
    assert e4["overlapping_prior_accesses_by_other_experiments"] == []


def test_ledger_must_be_committed(tmp_path):
    from axiom.experiments.governance import check_ledger_committed

    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    check_ledger_committed(tmp_path, "ledger.jsonl")  # absent and untracked: fine
    (tmp_path / "ledger.jsonl").write_text('{"x": 1}\n')
    with pytest.raises(GovernanceError):
        check_ledger_committed(tmp_path, "ledger.jsonl")  # untracked entries
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "l")
    check_ledger_committed(tmp_path, "ledger.jsonl")
    (tmp_path / "ledger.jsonl").write_text("")
    with pytest.raises(GovernanceError):
        check_ledger_committed(tmp_path, "ledger.jsonl")  # history edited
    (tmp_path / "ledger.jsonl").unlink()
    with pytest.raises(GovernanceError):
        check_ledger_committed(tmp_path, "ledger.jsonl")  # history deleted


def test_code_root_mismatch_is_refused(tmp_path):
    from axiom.experiments.governance import check_code_root

    check_code_root(repo_root())
    with pytest.raises(GovernanceError):
        check_code_root(tmp_path)
