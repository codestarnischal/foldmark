# AXIOM — Adaptive Quantitative Intelligence and Optimization Machine

A reproducible, auditable quantitative research engine for an individual Canadian investor.
**Research / paper mode only. It cannot place orders.** Nothing here is investment advice, and
no method guarantees profits. Holding cash and passive portfolios are legitimate outcomes.

Governing specification: [CLAUDE.md](CLAUDE.md). Current evidence: [docs/VALIDATION_REPORT.md](docs/VALIDATION_REPORT.md).

## Quick start
```bash
uv sync                      # locked dependencies (uv.lock)
uv run pytest -q             # synthetic, deterministic test suite
uv run axiom ingest          # download free data into the immutable raw store (needs network)
uv run axiom integrity       # cross-source integrity audit -> docs/DATA_INTEGRITY.md
uv run axiom verify-raw      # re-hash raw snapshots
uv run axiom run EXP-0001    # run a committed preregistered experiment (records holdout access)
```

## What exists (M0–M1, partial M2)
* Provenance-carrying data layer for the Kenneth French library, FRED and Bank of Canada:
  immutable content-addressed raw snapshots, schema and quality checks, cross-source FX
  verification, and an exchange-calendar audit.
* Causal daily backtest engine: truncated read-only history, mandatory execution lag ≥ 1, drifting
  holdings, exact fixed-point transaction costs, an independent risk-veto engine, and fail-closed
  data gaps.
* Baselines: cash, buy-and-hold, equal weight, cross-sectional momentum, naive historical-mean
  ranking, and a trend filter.
* Statistics: stationary bootstrap, PSR/DSR, Newey–West, Holm, information coefficients, cost
  stress and break-even cost.
* Governance: committed preregistrations, a holdout-access ledger, run manifests (git commit,
  data hashes, environment), and mechanical acceptance criteria.

## Data limitations (read before interpreting anything)
The research universe consists of academic industry portfolios. They are **not tradable**
instruments. Canadian-listed securities are not covered yet. See
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
