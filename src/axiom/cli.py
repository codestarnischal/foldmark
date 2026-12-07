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
                out = run_once(
                    js, f"forecast:{s}", "forecast", s, functools.partial(job, s), owner="cli"
                )
                ran += out.status == "DONE"
                done += out.status == "ALREADY_DONE"
            problems = fc.verify(eng, store)
            print(
                f"{fc.MODEL_ID} v{fc.MODEL_VERSION} on the SYNTHETIC fixture (illustrative; not validated)"
            )
            print(
                f"  sessions 0..{through}: {ran} jobs ran, {done} already done; store {store.counts()}"
            )
            for h in fc.HORIZONS:
                c = fc.calibration(store, h, through)
                n = c["scored"]
                in80 = f"{c['in_80'] / n:.1%}" if n else "n/a"
                in90 = f"{c['in_90'] / n:.1%}" if n else "n/a"
                print(
                    f"  h={h:>2}: scored {n}, no outcome {c['no_outcome']}, in 80% band {in80}, "
                    f"in 90% band {in90}, mean pinball {c['mean_pinball']}"
                )
            if args.show is not None:
                for r in store.forecasts(session=args.show):
                    q = r["quantiles"]
                    print(
                        f"  s{args.show} {r['instrument_id']:<13} h={r['horizon_sessions']:>2} mean {r['distribution']['mean']}"
                        f" 80% [{q['0.10']}, {q['0.90']}] net {r['expected_net']} {r['forecast_id']}"
                    )
            print(
                "  verify: "
                + (
                    "every record and score recomputes from the fixture"
                    if not problems
                    else f"{len(problems)} problems: {problems[:5]}"
                )
            )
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
    """Run the Practice API (SYNTHETIC fixture, simulated money). Loopback unless a public demo."""
    import uvicorn

    from axiom.api import logs
    from axiom.api.app import create_app
    from axiom.api.config import Settings

    settings = Settings.from_env()
    settings.validate()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not settings.public_demo:
        print(
            "refusing to bind a non-loopback address: this is a local demo service "
            "(a hosted public demo sets FOLDMARK_PUBLIC_DEMO=1)",
            file=sys.stderr,
        )
        return 2
    if settings.public_demo:
        print(
            "PUBLIC DEMO: SYNTHETIC data, simulated money, demo sign-in; no broker, no live trading"
        )
    # Redacted, query-free access lines replace uvicorn's own access log (axiom.api.logs).
    logs.configure(json_lines=os.environ.get("FOLDMARK_LOG_FORMAT", "text") == "json")
    keyfile = certfile = None
    if args.tls_self_signed:
        from axiom.security.workload_tls import ephemeral_server_cert

        key, cert = ephemeral_server_cert(Path(tempfile.mkdtemp(prefix="foldmark-tls-")))
        keyfile, certfile = str(key), str(cert)
    scheme = "https" if certfile else "http"
    print(
        f"Foldmark Practice API on {scheme}://{args.host}:{args.port} (data: {settings.data_dir})"
    )
    uvicorn.run(
        create_app(settings),
        host=args.host,
        port=args.port,
        log_level="info",
        access_log=False,
        ssl_keyfile=keyfile,
        ssl_certfile=certfile,
    )
    return 0


def _dataplane(args: argparse.Namespace) -> int:
    """Record/replay demo of the canonical data plane: the SYNTHETIC fixture plus the newest
    recorded Bank of Canada FX snapshot (REAL, if present), or one live Valet request."""
    import hashlib
    from datetime import UTC, datetime, timedelta

    from axiom.dataplane import views
    from axiom.dataplane.events import EventKind, Origin
    from axiom.dataplane.providers import boc_fx
    from axiom.dataplane.providers import fixture as fixture_provider
    from axiom.dataplane.store import EventStore
    from axiom.execution.acceptance import FIXTURE_DIR

    db = (
        Path(args.db)
        if args.db
        else Path(tempfile.mkdtemp(prefix="axiom-dp-")) / "dataplane.sqlite"
    )
    store = EventStore(db)
    fixture_events = fixture_provider.events(FIXTURE_DIR)
    added = sum(r.inserted for r in store.extend(fixture_events))
    print(f"fixture (SYNTHETIC): {len(fixture_events)} events, {added} new")
    if args.live:
        try:
            text, at = boc_fx.fetch_live(start_date=args.live_start)
        except Exception as exc:  # network refused, provider error: fail closed, report
            print(f"Bank of Canada live request failed closed: {type(exc).__name__}: {exc}")
            return 4
        batch = boc_fx.parse(text, at, Origin.OBSERVED, "valet-live")
    else:
        try:
            text, at, snap = boc_fx.load_recorded(raw_dir())
        except FileNotFoundError:
            print(
                "no recorded Bank of Canada snapshot under data/raw (run `axiom ingest --only boc_fxusdcad`)"
            )
            batch = None
        else:
            batch = boc_fx.parse(text, at, Origin.RECORDED, f"valet:{snap[:12]}")
    if batch is not None:
        rep = boc_fx.ingest(store, batch)
        origin = batch.events[0].origin.value if batch.events else "?"
        print(
            f"Bank of Canada FXUSDCAD ({origin}): {rep.stored} stored, {rep.unchanged} unchanged, "
            f"{rep.revised} revised, {rep.skipped_missing} empty dates; {rep.first}..{rep.last}"
        )
        print(f"  {boc_fx.ATTRIBUTION}")
        if batch.events:
            last = batch.events[-1]
            for probe in (last.observed_at - timedelta(seconds=1), last.observed_at):
                rate, ev = views.fx_rate(store, "USD", "CAD", probe, timedelta(days=5))
                print(
                    f"  as of {probe.isoformat()}: USD/CAD {rate} (fixing {ev.observed_at.date()}, "
                    f"{','.join(sorted(q.value for q in ev.quality))})"
                )
    as_of = (
        datetime.fromisoformat(args.as_of)
        if args.as_of
        else datetime(2026, 3, 3, 22, 30, tzinfo=UTC)  # fixture session 40, after its bars
    )
    universe = [*views.universe(store, fixture_provider.UNIVERSE, as_of.date(), as_of), "syn:omega"]
    rows = views.coverage(store, universe, as_of)
    print(f"coverage as of {as_of.isoformat()}: {views.coverage_summary(rows)}")
    for r in rows:
        age = "-" if r.age_seconds is None else f"{r.age_seconds / 3600:.1f}h"
        print(
            f"  {r.instrument_id:14s} {r.status:18s} session={r.session:7s} feed={r.feed_mode} "
            f"origin={r.origin} age={age}"
        )
    digest = hashlib.sha256()
    for kind in EventKind:
        for ev in store.visible(kind, datetime(2100, 1, 1, tzinfo=UTC)):
            digest.update(ev.event_id.encode())
    print(f"store {db}: {store.count()} events; content digest {digest.hexdigest()[:16]}")
    store.close()
    return 0


def _routing_drill(args: argparse.Namespace) -> int:
    from axiom.routing.drill import run_drill

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(args.dir) if args.dir else Path(tmp)
        results = run_drill(root)
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.name:<{width}}  {r.detail}")
    passed = sum(r.passed for r in results)
    print(
        f"routing drill: {passed}/{len(results)} scenarios passed "
        "(contract broker double, offline; no real broker, no network)"
    )
    return 0 if passed == len(results) else 1


def _routing_capabilities(args: argparse.Namespace) -> int:
    from axiom.routing.broker import CAPABILITY_MATRIX

    for name, c in CAPABILITY_MATRIX.items():
        kinds = ",".join(sorted(t.value for t in c.order_types)) or "-"
        tifs = ",".join(sorted(t.value for t in c.time_in_force)) or "-"
        print(
            f"{name}: scope={c.connection_scope} orders={kinds} tif={tifs} "
            f"fractional={c.fractional} client-ids+lookup={c.client_order_ids and c.order_lookup} "
            f"simulated={c.simulated} production-approved={c.production_approved}\n"
            f"    source: {c.verified_from}"
        )
    return 0


def _research_eap_synthetic(args: argparse.Namespace) -> int:
    from axiom.alpha.eap_synthetic import REGIMES, run, waiting_test
    from axiom.alpha.execution_aware import COMPONENTS

    ablations = tuple(frozenset({c}) for c in COMPONENTS) if args.ablations else ()
    print(
        "EXP-0004 synthetic behaviour checks (SYNTHETIC: known-answer markets, not market "
        "evidence; the real-data run is blocked on licensed OHLC and quote data)"
    )
    for name, regime in REGIMES.items():
        res = run(regime, forecast=args.forecast, ablations=ablations, seed=args.seed)
        print(f"\n{name} (forecast={args.forecast}, seed={args.seed})")
        for key, r in res.items():
            sm = r.summary()
            shares = ", ".join(f"{a} {v:.1%}" for a, v in sm.shares.items() if v)
            print(
                f"  {key:<26} n={sm.decisions:<5} mean {sm.mean_bps:7.2f} bps "
                f"[{sm.ci_lo_bps:6.2f}, {sm.ci_hi_bps:6.2f}]  {shares}"
            )
        w = waiting_test(res)
        print(
            f"  waiting test (limit_always - market, paired): {w['mean_bps']:.2f} bps "
            f"+/- {w['se_bps']:.2f} (n={w['pairs']})"
        )
    return 0


def _security_acceptance(args: argparse.Namespace) -> int:
    from axiom.security import acceptance

    rows = acceptance.run_matrix(transport=not args.no_transport)
    print(acceptance.render(rows))
    if args.json:
        Path(args.json).write_text(acceptance.as_json(rows) + "\n")
        print(f"rows written to {args.json}")
    if args.markdown:
        Path(args.markdown).write_text(acceptance.markdown(rows) + "\n")
        print(f"table written to {args.markdown}")
    return 0 if rows and all(r.passed for r in rows) else 1


def _security_tls(args: argparse.Namespace) -> int:
    from axiom.security import pqtls

    results = pqtls.run_suite()
    print(pqtls.render(results))
    return 0 if all(r.passed for r in results) else 1


def _security_probe(args: argparse.Namespace) -> int:
    import json as _json

    from axiom.security import pqtls

    out = pqtls.probe(args.host, args.port, args.policy)
    print(_json.dumps(out, indent=2, sort_keys=True))
    if out.get("proxy_variables_set"):
        print("note: proxy variables are set; behind an intercepting proxy this measures the proxy")
    return 0 if out.get("ok") else 1


def _data_dir(args: argparse.Namespace) -> Path:
    return Path(args.data_dir or os.environ.get("FOLDMARK_DATA_DIR", "var/foldmark-demo"))


def _ops_incident(args: argparse.Namespace) -> int:
    import json as _json

    from axiom.api import ops

    try:
        out = ops.incident(_data_dir(args), args.action, args.reason, args.actor)
    except ops.OpsError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(_json.dumps(out, indent=2, sort_keys=True))
    return 0


def _ops_keygen(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from axiom.security.signing import KeyRegistry, LocalMLDSA65Signer

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    key, reg = out / "backup-signing.key", out / "key-registry.json"
    if key.exists() or reg.exists():
        print(f"refused: {out} already holds a key; rotate instead of overwriting", file=sys.stderr)
        return 1
    signer = LocalMLDSA65Signer()
    signer.save(key)
    reg.write_text(KeyRegistry.start(signer, datetime.now(UTC).isoformat()).to_json() + "\n")
    print(
        f"ML-DSA-65 backup signing key written to {key} (mode 0600; keep it outside data directories)"
    )
    print(f"key registry: {reg}; pinned root key id: {signer.key_id}")
    return 0


def _ops_backup(args: argparse.Namespace) -> int:
    import json as _json

    from axiom.api import ops
    from axiom.security.signing import LocalMLDSA65Signer

    try:
        m = ops.backup(
            _data_dir(args), Path(args.out), LocalMLDSA65Signer.load(Path(args.signing_key))
        )
    except ops.OpsError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(_json.dumps({k: v for k, v in m.items() if k != "signature"}, indent=2, sort_keys=True))
    return 0


def _ops_restore(args: argparse.Namespace) -> int:
    import json as _json

    from axiom.api import ops
    from axiom.security.signing import KeyRegistry

    try:
        out = ops.restore(
            Path(args.backup),
            Path(args.data_dir),
            KeyRegistry.from_json(Path(args.registry).read_text()),
            args.pinned_root,
        )
    except ops.OpsError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(_json.dumps(out, indent=2, sort_keys=True))
    return 0


def _ops_restore_drill(args: argparse.Namespace) -> int:
    from axiom.api import ops

    with tempfile.TemporaryDirectory(prefix="foldmark-restore-drill-") as tmp:
        steps = ops.restore_drill(Path(tmp))
    print(ops.drill_report(steps))
    if args.json:
        Path(args.json).write_text(ops.drill_json(steps) + "\n")
    return 0 if all(s.passed for s in steps) else 1


def _infra_check(args: argparse.Namespace) -> int:
    """Static reference and policy checks on infra/terraform (no Terraform, no AWS account)."""
    from axiom.infra import policy

    root = Path(args.root) if args.root else repo_root() / "infra" / "terraform"
    report = policy.run(root, Path(args.plan) if args.plan else None)
    print(policy.render(report))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(report.as_json() + "\n")
    return 0 if report.ok else 1


def _infra_prices(args: argparse.Namespace) -> int:
    """Refresh infra/pricing/prices.json from the public AWS Price List (network, no account)."""
    from axiom.infra import costs

    out = Path(args.out) if args.out else repo_root() / "infra" / "pricing" / "prices.json"
    try:
        snapshot = costs.refresh(out)
    except costs.PriceError as e:
        print(f"price refresh failed: {e}", file=sys.stderr)
        return 1
    print(f"wrote {len(snapshot['prices'])} prices from {len(snapshot['offers'])} offers to {out}")
    for name, offer in snapshot["offers"].items():
        print(f"  {name}: version {offer['version']} ({offer['publicationDate']})")
    return 0


def _infra_cost(args: argparse.Namespace) -> int:
    """Monthly estimate for one environment from its tfvars and the committed price snapshot."""
    from axiom.infra import costs

    root = Path(args.root) if args.root else repo_root() / "infra" / "terraform"
    prices_path = (
        Path(args.prices) if args.prices else repo_root() / "infra" / "pricing" / "prices.json"
    )
    if not prices_path.exists():
        print(f"no price snapshot at {prices_path}: run `axiom infra prices`", file=sys.stderr)
        return 1
    est = costs.estimate(root, args.env, costs.Prices.load(prices_path))
    print(costs.render(est))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(est.as_json() + "\n")
    return 0 if not est.budget_usd or est.running <= est.budget_usd else 1


def _worker(args: argparse.Namespace) -> int:
    """A separate engine worker process. Refused in this build: see docs/CLOUD.md (R-ENG-1/2)."""
    print(
        "refused: a separate worker process needs the shared PostgreSQL store (R-ENG-1) and the "
        "worker/API split (R-ENG-2), which this build does not have. The engine worker runs "
        "inside `axiom serve` (FOLDMARK_WORKER=1) on a single task. See docs/CLOUD.md.",
        file=sys.stderr,
    )
    return 2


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
    s = sub.add_parser(
        "forecast", help="E3: record, score and verify fixture forecast distributions"
    )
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
    s = sub.add_parser("dataplane", help="canonical data plane record/replay demo and coverage")
    s.add_argument("--db", default=None, help="event store path (default: a new temporary file)")
    s.add_argument("--as-of", default=None, help="coverage time, ISO 8601 with offset")
    s.add_argument("--live", action="store_true", help="one live Bank of Canada Valet request")
    s.add_argument("--live-start", default=None, help="start_date for the live request")
    s.set_defaults(fn=_dataplane)
    s = sub.add_parser("routing", help="order routing: offline failure drill and capabilities")
    rs = s.add_subparsers(dest="routing_cmd", required=True)
    r = rs.add_parser(
        "drill", help="run every routing failure scenario against the contract double"
    )
    r.add_argument("--dir", default=None, help="keep the scenario databases here (must be new)")
    r.set_defaults(fn=_routing_drill)
    r = rs.add_parser("capabilities", help="print the broker capability matrix")
    r.set_defaults(fn=_routing_capabilities)
    s = sub.add_parser("research", help="research checks that need no real data")
    rs2 = s.add_subparsers(dest="research_cmd", required=True)
    r = rs2.add_parser("eap-synthetic", help="EXP-0004 execution-aware policy on synthetic markets")
    r.add_argument("--forecast", choices=["oracle", "estimated"], default="estimated")
    r.add_argument("--seed", type=int, default=11)
    r.add_argument("--ablations", action="store_true", help="also run every one-component ablation")
    r.set_defaults(fn=_research_eap_synthetic)
    s = sub.add_parser("security", help="security acceptance checks (loopback, SYNTHETIC)")
    ss = s.add_subparsers(dest="security_cmd", required=True)
    r = ss.add_parser("acceptance", help="run the security acceptance matrix (docs/SECURITY.md)")
    r.add_argument("--json", help="also write the rows as JSON to this path")
    r.add_argument("--markdown", help="also write the rows as a Markdown table to this path")
    r.add_argument("--no-transport", action="store_true", help="skip the TLS rows")
    r.set_defaults(fn=_security_acceptance)
    r = ss.add_parser("tls", help="hybrid TLS 1.3 loopback scenarios only")
    r.set_defaults(fn=_security_tls)
    r = ss.add_parser("probe", help="measure a real endpoint's TLS version and key-exchange group")
    r.add_argument("host")
    r.add_argument("--port", type=int, default=443)
    r.add_argument("--policy", choices=("viewer", "hybrid-only"), default="viewer")
    r.set_defaults(fn=_security_probe)
    s = sub.add_parser("ops", help="operator tools: incident shutdown, signed backup and restore")
    os_ = s.add_subparsers(dest="ops_cmd", required=True)
    r = os_.add_parser("incident", help="open, clear or show an incident shutdown")
    r.add_argument("action", choices=("open", "clear", "status"))
    r.add_argument("--data-dir", help="defaults to FOLDMARK_DATA_DIR or var/foldmark-demo")
    r.add_argument("--reason", default="")
    r.add_argument("--actor", default=os.environ.get("USER", ""))
    r.set_defaults(fn=_ops_incident)
    r = os_.add_parser("keygen", help="create an ML-DSA-65 backup signing key and its registry")
    r.add_argument("--out", required=True, help="a directory outside every data directory")
    r.set_defaults(fn=_ops_keygen)
    r = os_.add_parser("backup", help="online backup of a data directory with a signed manifest")
    r.add_argument("--data-dir")
    r.add_argument("--out", required=True)
    r.add_argument("--signing-key", required=True)
    r.set_defaults(fn=_ops_backup)
    r = os_.add_parser("restore", help="verify a backup and restore it into a new directory")
    r.add_argument("--backup", required=True)
    r.add_argument("--data-dir", required=True)
    r.add_argument("--registry", required=True)
    r.add_argument("--pinned-root", required=True)
    r.set_defaults(fn=_ops_restore)
    r = os_.add_parser("restore-drill", help="back up, restore and tamper in temporary directories")
    r.add_argument("--json")
    r.set_defaults(fn=_ops_restore_drill)
    s = sub.add_parser("serve", help="run the local Practice API on loopback (demo, SYNTHETIC)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")))
    s.add_argument(
        "--tls-self-signed",
        action="store_true",
        help="serve HTTPS with a certificate generated at start (load balancer to task hop)",
    )
    s.set_defaults(fn=_serve)
    s = sub.add_parser("worker", help="separate engine worker process (refused: R-ENG-1/2)")
    s.set_defaults(fn=_worker)
    s = sub.add_parser("infra", help="infrastructure checks that need no Terraform or AWS account")
    is_ = s.add_subparsers(dest="infra_cmd", required=True)
    r = is_.add_parser("check", help="reference and policy checks on infra/terraform")
    r.add_argument("--root", help="Terraform root (default: infra/terraform)")
    r.add_argument("--plan", help="`terraform show -json` output to check as well")
    r.add_argument("--json", help="write the report as JSON to this path")
    r.set_defaults(fn=_infra_check)
    r = is_.add_parser("prices", help="refresh the AWS list-price snapshot (public, no account)")
    r.add_argument("--out", help="snapshot path (default: infra/pricing/prices.json)")
    r.set_defaults(fn=_infra_prices)
    r = is_.add_parser("cost", help="monthly cost estimate for one environment; fails over budget")
    r.add_argument("--env", required=True, choices=("staging", "production"))
    r.add_argument("--root", help="Terraform root (default: infra/terraform)")
    r.add_argument("--prices", help="price snapshot (default: infra/pricing/prices.json)")
    r.add_argument("--json", help="write the estimate as JSON to this path")
    r.set_defaults(fn=_infra_cost)
    args = p.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
