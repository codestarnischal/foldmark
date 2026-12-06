"""E1 acceptance on the SYNTHETIC fixture, plus proof that the acceptance run can fail."""

import dataclasses
from decimal import Decimal

import pytest

from axiom.execution import acceptance, engine
from axiom.execution.fixtures import generated_bytes, verify_fixture
from axiom.paths import repo_root

FIX = repo_root() / "tests" / "fixtures" / "synthetic_market_v1"


def test_fixture_manifest_and_regeneration():
    assert verify_fixture(FIX) == []
    for name, b in generated_bytes().items():
        assert (FIX / name).read_bytes() == b


def test_fixture_tamper_is_detected(tmp_path):
    import shutil

    d = tmp_path / "fx"
    shutil.copytree(FIX, d)
    p = d / "bars.csv"
    p.write_text(p.read_text().replace("12.50", "12.60", 1))
    assert any("bars.csv" in x for x in verify_fixture(d))


def test_e1_acceptance_passes(tmp_path):
    rep = acceptance.run_acceptance(tmp_path / "e1.sqlite")
    failed = [(c.name, c.expected, c.actual) for c in rep.checks if not c.passed]
    assert failed == []
    assert len(rep.checks) >= 45


def test_acceptance_refuses_existing_ledger(tmp_path):
    p = tmp_path / "e1.sqlite"
    p.write_bytes(b"")
    with pytest.raises(FileExistsError):
        acceptance.run_acceptance(p)


def test_acceptance_detects_a_wrong_cost_model(tmp_path, monkeypatch):
    # Mutation check: a CAD 0.25 FX minimum must break the hand-computed $1,999.70 outcome.
    real = engine.CostConfig
    monkeypatch.setattr(
        engine, "CostConfig", lambda: dataclasses.replace(real(), fx_min_fee_cad=Decimal("0.25"))
    )
    rep = acceptance.run_acceptance(tmp_path / "e1.sqlite")
    names = {c.name for c in rep.checks if not c.passed}
    assert "onboarding.final.total_cad" in names and "onboarding.fx" in names


def test_no_trade_explanation_comes_from_the_record(tmp_path):
    rep = acceptance.run_acceptance(tmp_path / "e1.sqlite")
    text = acceptance.explain(rep.decisions["no_trade"])
    assert "COST_EXCEEDS_EDGE" in text and "STALE_QUOTE" in text and "Action: ABSTAIN" in text


def test_fixture_backtest_known_answers():
    from axiom.execution.fixture_backtest import run_fixture_backtest

    out = run_fixture_backtest(FIX)
    res = {r["strategy"]: r for r in out["results"]}
    assert all(r["status"] == "OK" for r in res.values())
    assert res["cash"]["final_wealth"] == 1.0
    # flat prices: the only effect is one 10 bps purchase. Costs are paid from the traded
    # wealth, so buying x with x + 0.001x = 1 leaves x = 1/1.001 invested.
    assert res["buy_hold_50_50"]["final_wealth"] == pytest.approx(1 / 1.001, abs=1e-6)
    # momentum: alpha chosen at the 2026-02-27 close (s38), bought at the next close (s39, 12.40),
    # held to s64 (12.74): (1/1.001) x 12.74 / 12.40; the s60 decision re-targets 100% alpha (no trade)
    mom = res["momentum_20s_top1"]
    assert mom["final_wealth"] == pytest.approx(12.74 / 12.40 / 1.001, abs=1e-6)
    assert mom["n_trades"] == 2 and mom["turnover"] == pytest.approx(1 / 1.001, abs=1e-6)
    assert mom["decisions"][0] == {
        "decision": "2026-02-27",
        "execution": "2026-03-02",
        "risk": "APPROVED",
    }
    assert mom["final_weights"] == {"syn:alpha": 1.0}


def test_cli_replay_and_tamper_exit_codes(tmp_path, capsys):
    import sqlite3

    from axiom.cli import main

    db = tmp_path / "e1.sqlite"
    assert main(["acceptance", "--db", str(db)]) == 0
    assert main(["replay", "--db", str(db)]) == 0
    assert "hash chain verified" in capsys.readouterr().out
    con = sqlite3.connect(db)
    con.execute(
        "UPDATE events SET payload = replace(payload, '1000.00', '1.00') WHERE kind = 'DEPOSIT'"
    )
    con.commit()
    con.close()
    assert main(["replay", "--db", str(db)]) == 3
    assert main(["fixture", "verify"]) == 0
