#!/usr/bin/env bash
# Offline verification: no network, keys, broker or paid data. Every step must pass.
# Usage: scripts/verify.sh   (from a clean checkout; installs the locked environment first)
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

uv sync --frozen --extra llm   # the optional SDK, so its request-shape test runs (no network call)
uv run ruff check src tests
uv run ruff format --check src/axiom/execution tests/unit/test_money.py tests/unit/test_e1_*.py \
  tests/unit/test_e3_*.py tests/integration/test_e1_acceptance.py src/axiom/security tests/unit/test_security.py \
  src/axiom/dataplane tests/unit/test_dataplane.py src/axiom/routing tests/unit/test_routing.py \
  src/axiom/alpha tests/unit/test_execution_aware.py src/axiom/api/ops.py tests/integration/test_security_ops.py \
  src/axiom/api/logs.py tests/integration/test_api_edge.py src/axiom/infra tests/unit/test_infra_policy.py \
  src/axiom/cli.py tests/unit/test_infra_costs.py tests/unit/test_workflows.py \
  tests/unit/test_comprehension_doc.py
uv run mypy src
uv run pytest -q
uv run axiom fixture verify
uv run axiom backtest
uv run axiom scan --session 40
uv run axiom acceptance --db "$tmp/e1.sqlite" --explain
uv run axiom replay --db "$tmp/e1.sqlite"
uv run axiom forecast --db "$tmp/engine.sqlite"
uv run axiom forecast --db "$tmp/engine.sqlite"   # second run: every job already done, nothing added
uv run axiom dataplane --db "$tmp/dataplane.sqlite"
uv run axiom dataplane --db "$tmp/dataplane.sqlite"   # replay: nothing new, same content digest
uv run axiom security acceptance   # transport, identity, authorization, receipts, keys, recovery, incident
uv run axiom infra check   # Terraform references and security/cost rules (no Terraform or AWS needed)
uv run axiom infra cost --env staging      # committed price snapshot; fails above the budget alarm
uv run axiom infra cost --env production
uv run axiom routing drill
uv run axiom research eap-synthetic   # SYNTHETIC behaviour checks for EXP-0004
echo "verify.sh: all steps passed"
