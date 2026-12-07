"""Session jobs: run once, leases, crash recovery and bounded retries."""

from __future__ import annotations

import pytest

from axiom.execution import forecast as fc
from axiom.execution.acceptance import build_engine
from axiom.execution.jobs import JobError, JobStore, run_once


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def js(tmp_path, clock):
    s = JobStore(tmp_path / "engine.sqlite", clock=clock)
    yield s
    s.close()


def test_a_done_job_never_runs_again(js):
    calls = []
    first = run_once(js, "k:1", "test", 1, lambda: calls.append(1) or {"n": len(calls)}, owner="a")
    second = run_once(js, "k:1", "test", 1, lambda: calls.append(1) or {"n": len(calls)}, owner="b")
    assert (first.status, second.status) == ("DONE", "ALREADY_DONE")
    assert calls == [1] and second.result == {"n": 1}


def test_a_live_lease_blocks_and_an_expired_one_is_taken_over(js, clock):
    assert js.claim("k:2", "test", 2, "a", lease_s=30, max_attempts=3)[0] == "CLAIMED"
    assert (
        run_once(js, "k:2", "test", 2, lambda: {"x": 1}, owner="b", lease_s=30).status == "LEASED"
    )
    clock.t += 31  # runner "a" crashed: its lease expires
    out = run_once(js, "k:2", "test", 2, lambda: {"x": 1}, owner="b", lease_s=30)
    assert out.status == "DONE" and out.attempt == 2
    with pytest.raises(JobError, match="lease lost"):
        js.finish("k:2", "a", {"late": True})  # the crashed runner cannot overwrite the result
    assert js.get("k:2")["result"] == {"x": 1}


def test_failures_are_recorded_retried_then_held(js):
    def boom() -> dict:
        raise RuntimeError("no data")

    for attempt in (1, 2, 3):
        with pytest.raises(RuntimeError):
            run_once(js, "k:3", "test", 3, boom, owner="a", max_attempts=3)
        row = js.get("k:3")
        assert (
            row["status"] == "FAILED" and row["attempts"] == attempt and "no data" in row["error"]
        )
    assert run_once(js, "k:3", "test", 3, lambda: {}, owner="a", max_attempts=3).status == "GAVE_UP"
    assert js.summary()["failed"][0]["job_key"] == "k:3"


def test_forecast_job_rerun_after_a_crash_adds_nothing(tmp_path, js, clock):
    eng = build_engine(tmp_path / "ledger.sqlite")
    store = fc.ForecastStore(tmp_path / "engine.sqlite")
    try:
        # runner "a" claims the job and writes its effects, then dies before marking it done
        assert (
            js.claim("forecast:40", "forecast", 40, "a", lease_s=30, max_attempts=3)[0] == "CLAIMED"
        )
        fc.record_session(eng, store, 40)
        before = store.counts()
        clock.t += 60
        out = run_once(
            js, "forecast:40", "forecast", 40, lambda: fc.record_session(eng, store, 40), owner="b"
        )
        assert out.status == "DONE" and out.attempt == 2
        assert out.result["forecasts_added"] == 0 and store.counts() == before
        assert fc.verify(eng, store) == []
    finally:
        store.close()
        eng.ledger.close()
