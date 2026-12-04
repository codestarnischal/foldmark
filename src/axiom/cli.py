"""AXIOM command-line interface (research/paper only — there is no order submission command)."""

from __future__ import annotations

import argparse
import json
import sys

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
    args = p.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
