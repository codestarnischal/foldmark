"""AXIOM command-line interface (research/paper only — there is no order submission command).

Engine-slice commands run on the SYNTHETIC fixture (tests/fixtures/synthetic_market_v1) and
write only to a ledger file you name or to a temporary one; none can reach a broker.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import sys
import tempfile
from pathlib import Path

from axiom.paths import raw_dir, repo_root


def _ingest(args: argparse.Namespace) -> int:
    from axiom.data.datasets import ingest_all

    rc = 0
    for r in ingest_all(only=args.only or None):
        flag = "" if r.status == "ok" else "  <-- FAILED QC (fail closed)"
        print(
            f"{r.dataset:18s} {r.status:6s} {r.snapshot_id[:12]} vintage={r.vintage} rows={r.rows} "
            f"{r.start}..{r.end}{flag}"
        )
        for i in r.issues:
            print(f"    {i['severity']:8s} {i['code']} ({i['count']}) {i['examples'][:3]}")
        if r.status != "ok":
            rc = 2
    return rc


def _integrity(args: argparse.Namespace) -> int:
    from axiom.data.integrity import render_markdown, run_integrity_audit

    md = render_markdown(run_integrity_audit())
    out = repo_root() / "docs" / "DATA_INTEGRITY.md"
    out.write_text(md)
    print(md)
    return 0


def _verify_raw(args: argparse.Namespace) -> int:
    from axiom.storage.raw_store import RawStore

    problems = RawStore(raw_dir()).verify_all()
    print("\n".join(problems) if problems else "all raw snapshots verified")
    return 1 if problems else 0


def _run(args: argparse.Namespace) -> int:
    from axiom.experiments.runner import run_experiment

    out = run_experiment(
        args.experiment_id, allow_dirty_code=args.allow_dirty, n_boot_override=args.n_boot
    )
    print(
        json.dumps(
            {k: out[k] for k in ("run_id", "decision", "report_path", "artifacts")}, indent=2
        )
    )
    for k, v in out["criteria"].items():
        print(
            f"  {k}: {'PASS' if v['pass'] else 'FAIL'}  value={v['value']}  threshold {v['threshold']}"
        )
    return 0


FIXTURE = "tests/fixtures/synthetic_market_v1"


def _fixture_dir(args: argparse.Namespace) -> Path:
    return Path(args.dir) if getattr(args, "dir", None) else repo_root() / FIXTURE


def _fixture_verify(args: argparse.Namespace) -> int:
    from axiom.execution.fixtures import verify_fixture

    d = _fixture_dir(args)
    problems = verify_fixture(d)
    print(
        "\n".join(problems) if problems else f"{d}: manifest hashes and byte-exact regeneration OK"
    )
    return 1 if problems else 0


def _fixture_regenerate(args: argparse.Namespace) -> int:
    from axiom.execution.fixtures import generated_bytes

    out = Path(args.out)
    if out.exists():
        print(f"refusing to write into existing path {out}; the committed fixture is immutable")
        return 2
    out.mkdir(parents=True)
    for name, b in generated_bytes().items():
        (out / name).write_bytes(b)
    same = [n for n, b in generated_bytes().items() if (_fixture_dir(args) / n).read_bytes() == b]
    print(f"wrote {len(same)} data files to {out}; identical to committed fixture: {sorted(same)}")
    return 0


def _acceptance(args: argparse.Namespace) -> int:
    from axiom.execution.acceptance import explain, render, run_acceptance

    with tempfile.TemporaryDirectory(prefix="axiom-e1-") as tmp:
        db = Path(args.db) if args.db else Path(tmp) / "e1.sqlite"
        rep = run_acceptance(db)
        print(render(rep))
        if args.explain:
            print("\nNo-trade decision, explained from its stored record:")
            print(explain(rep.decisions["no_trade"]))
        if args.db:
            print(f"\nledger kept at {db} (inspect with: axiom replay --db {db})")
    return 0 if rep.passed else 1


def _scan(args: argparse.Namespace) -> int:
    from axiom.execution.acceptance import build_engine
    from axiom.execution.decisions import scan_universe
    from axiom.execution.fixtures import decision_time
    from axiom.execution.state import AccountState

    with tempfile.TemporaryDirectory(prefix="axiom-scan-") as tmp:
        eng = build_engine(Path(tmp) / "scan.sqlite")
        days = eng.market.session_dates
        if not 0 <= args.session < len(days):
            print(f"session must be in 0..{len(days) - 1}")
            return 2
        at = decision_time(days[args.session])
        universe = args.universe or [*sorted(eng.market.instruments), "syn:omega"]
        prm = {"universe": universe, "min_edge": args.min_edge}
        rows, counts = scan_universe(eng, AccountState("scan", "cli", "DEMO"), prm, at)
        eng.ledger.close()
    print(
        f"Scan as of {at.isoformat()} (SYNTHETIC fixture; model fixture-momentum-v1, not validated)"
    )
    print("  " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    for r in rows:
        why = "; ".join(f"{c}: {t}" for c, t in r.get("reasons", []))
        fc = (
            (
                f" mom20={r['momentum_20']} gross={r['expected_gross_20']} cost={r['est_round_trip_cost']}"
                f" net={r['expected_net_20']}"
            )
            if "expected_net_20" in r
            else ""
        )
        age = f" age={r['age_sessions']}" if "age_sessions" in r else ""
        print(f"  {r['instrument_id']:<14} {r['status']:<11}{age}{fc}  [{why}]")
    return 0


def _forecast(args: argparse.Namespace) -> int:
    """E3: record forecasts for sessions 0..N through the job runner, verify, and summarise."""
    from axiom.execution import forecast as fc
    from axiom.execution.acceptance import build_engine
    from axiom.execution.jobs import JobStore, run_once

    with tempfile.TemporaryDirectory(prefix="axiom-e3-") as tmp:
        db = Path(args.db) if args.db else Path(tmp) / "engine.sqlite"
        eng = build_engine(Path(tmp) / "ledger.sqlite")
        last = len(eng.market.session_dates) - 1
        through = last if args.through is None else args.through
        if not 0 <= through <= last:
            print(f"--through must be in 0..{last}")
            return 2
        store, js = fc.ForecastStore(db), JobStore(db)
        try:
            ran = done = 0
            def job(session: int) -> dict[str, int]:
                return fc.record_session(eng, store, session)

            for s in range(through + 1):
                out = run_once(js, f"forecast:{s}", "forecast", s, functools.partial(job, s), owner="cli")
                ran += out.status == "DONE"
                done += out.status == "ALREADY_DONE"
            problems = fc.verify(eng, store)
            print(f"{fc.MODEL_ID} v{fc.MODEL_VERSION} on the SYNTHETIC fixture (illustrative; not validated)")
            print(f"  sessions 0..{through}: {ran} jobs ran, {done} already done; store {store.counts()}")
            for h in fc.HORIZONS:
                c = fc.calibration(store, h, through)
                n = c["scored"]
                in80 = f"{c['in_80'] / n:.1%}" if n else "n/a"
                in90 = f"{c['in_90'] / n:.1%}" if n else "n/a"
                print(f"  h={h:>2}: scored {n}, no outcome {c['no_outcome']}, in 80% band {in80}, "
                      f"in 90% band {in90}, mean pinball {c['mean_pinball']}")
            if args.show is not None:
                for r in store.forecasts(session=args.show):
                    q = r["quantiles"]
                    print(f"  s{args.show} {r['instrument_id']:<13} h={r['horizon_sessions']:>2} mean {r['distribution']['mean']}"
                          f" 80% [{q['0.10']}, {q['0.90']}] net {r['expected_net']} {r['forecast_id']}")
            print("  verify: " + ("every record and score recomputes from the fixture" if not problems
                                  else f"{len(problems)} problems: {problems[:5]}"))
            if args.db:
                print(f"  store kept at {db}")
            return 0 if not problems else 1
        finally:
            store.close()
            js.close()
            eng.ledger.close()


def _backtest(args: argparse.Namespace) -> int:
    from axiom.execution.fixture_backtest import render, run_fixture_backtest

    out = run_fixture_backtest(_fixture_dir(args))
    print(json.dumps(out, indent=2) if args.json else render(out))
    return 0 if all(r["status"] == "OK" for r in out["results"]) else 1


def _open_existing_ledger(path: str):  # type: ignore[no-untyped-def]
    from axiom.execution.ledger import Ledger

    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"no ledger at {p}")
    return Ledger(p)


def _replay(args: argparse.Namespace) -> int:
    from axiom.execution.ledger import ReconciliationError

    led = _open_existing_ledger(args.db)
    try:
        led.verify_chain()
        for tenant, account, mode in led.accounts():
            st = led.load(tenant, account)  # replay from events + reconcile with the snapshot
            cash = {
                c: f"avail {b.available} resv {b.reserved} unsettled {b.unsettled}"
                for c, b in sorted(st.cash.items())
            }
            open_orders = [
                o
                for o, r in st.orders.items()
                if r.status not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
            ]
            print(
                f"{tenant}/{account} [{mode}] v{st.version} hash {st.state_hash()[:16]} "
                f"events {len(led.events(tenant, account))} paused={st.paused}"
            )
            print(f"    cash {cash}")
            print(f"    positions {dict(sorted(st.positions.items()))}  open orders {open_orders}")
            decs = [
                f"{e['payload']['decision_id']} {e['payload']['action']}"
                for e in led.events(tenant, account)
                if e["kind"] == "DECISION_RECORDED"
            ]
            print(
                f"    decisions {decs}  (explain with: axiom explain --db {args.db} --decision ID)"
            )
        print("hash chain verified; every account replays to its stored snapshot")
        return 0
    except ReconciliationError as e:
        print(f"RECONCILIATION FAILED (fail closed): {e}")
        return 3
    finally:
        led.close()


def _explain(args: argparse.Namespace) -> int:
    from axiom.execution.acceptance import explain

    led = _open_existing_ledger(args.db)
    try:
        for tenant, account, _ in led.accounts():
            for e in led.events(tenant, account):
                if (
                    e["kind"] == "DECISION_RECORDED"
                    and e["payload"]["decision_id"] == args.decision
                ):
                    print(explain(e["payload"]))
                    return 0
        print(f"no decision {args.decision}")
        return 1
    finally:
        led.close()


def _serve(args: argparse.Namespace) -> int:
    """Run the local Practice API (SYNTHETIC fixture, simulated money). Loopback only."""
    import uvicorn

    from axiom.api.app import create_app
    from axiom.api.config import Settings

    settings = Settings.from_env()
    settings.validate()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not settings.public_demo:
        print("refusing to bind a non-loopback address: this is a local demo service "
              "(a hosted public demo sets FOLDMARK_PUBLIC_DEMO=1)", file=sys.stderr)
        return 2
    if settings.public_demo:
        print("PUBLIC DEMO: SYNTHETIC data, simulated money, demo sign-in; no broker, no live trading")
    print(f"Foldmark Practice API on http://{args.host}:{args.port} (data: {settings.data_dir})")
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="axiom", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ingest", help="download raw data into the immutable store and normalize")
    s.add_argument("--only", nargs="*", help="dataset names from configs/data_sources.yaml")
    s.set_defaults(fn=_ingest)
    s = sub.add_parser("integrity", help="cross-dataset integrity audit -> docs/DATA_INTEGRITY.md")
    s.set_defaults(fn=_integrity)
    s = sub.add_parser("verify-raw", help="re-hash every raw snapshot")
    s.set_defaults(fn=_verify_raw)
    s = sub.add_parser("run", help="run a committed preregistered experiment")
    s.add_argument("experiment_id")
    s.add_argument("--allow-dirty", action="store_true", help="record and allow uncommitted code")
    s.add_argument("--n-boot", type=int, default=None, help="override (recorded as a deviation)")
    s.set_defaults(fn=_run)
    s = sub.add_parser(
        "fixture", help="SYNTHETIC fixture: verify hashes or regenerate to a new path"
    )
    fs = s.add_subparsers(dest="fixture_cmd", required=True)
    f = fs.add_parser("verify")
    f.add_argument("--dir", default=None)
    f.set_defaults(fn=_fixture_verify)
    f = fs.add_parser("regenerate")
    f.add_argument("--out", required=True, help="new directory (existing paths are refused)")
    f.set_defaults(fn=_fixture_regenerate)
    s = sub.add_parser("acceptance", help="E1 acceptance on the fixture (fresh disposable ledger)")
    s.add_argument("--db", default=None, help="new ledger path to keep (refused if it exists)")
    s.add_argument("--explain", action="store_true", help="print the no-trade explanation")
    s.set_defaults(fn=_acceptance)
    s = sub.add_parser("scan", help="read-only universe scan of the fixture at a session index")
    s.add_argument("--session", type=int, default=40)
    s.add_argument("--min-edge", default="0.0010")
    s.add_argument("--universe", nargs="*", default=None)
    s.set_defaults(fn=_scan)
    s = sub.add_parser("forecast", help="E3: record, score and verify fixture forecast distributions")
    s.add_argument("--through", type=int, default=None, help="last session index (default: all)")
    s.add_argument("--show", type=int, default=None, help="print the records made at this session")
    s.add_argument("--db", default=None, help="keep the forecast store at this path")
    s.set_defaults(fn=_forecast)
    s = sub.add_parser("backtest", help="reference-portfolio backtest on the fixture (SYNTHETIC)")
    s.add_argument("--dir", default=None)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=_backtest)
    s = sub.add_parser("replay", help="verify a ledger's hash chain and replay every account")
    s.add_argument("--db", required=True)
    s.set_defaults(fn=_replay)
    s = sub.add_parser("explain", help="explain a stored decision from its ledger record")
    s.add_argument("--db", required=True)
    s.add_argument("--decision", required=True)
    s.set_defaults(fn=_explain)
    s = sub.add_parser("serve", help="run the local Practice API on loopback (demo, SYNTHETIC)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")))
    s.set_defaults(fn=_serve)
    args = p.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
