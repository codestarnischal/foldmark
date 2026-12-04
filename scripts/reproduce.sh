#!/usr/bin/env bash
# Reproduce AXIOM's M1 evidence from scratch. Requires network access to the three data hosts.
# Note: re-running an experiment is recorded in research/holdout_ledger.jsonl as another access
# of its test period (non-confirmatory). Raw data downloaded later may differ (French data are
# rebuilt monthly); compare snapshot hashes with the run manifests.
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --frozen
uv run ruff check src tests
uv run pytest -q
uv run axiom ingest
uv run axiom verify-raw
uv run axiom integrity
if [[ "${AXIOM_RERUN_EXPERIMENTS:-0}" == "1" ]]; then
  uv run axiom run EXP-0001
  uv run axiom run EXP-0002
fi
