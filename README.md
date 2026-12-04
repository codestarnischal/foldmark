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

## What exists (M0–M2 gates met; M3 started)
* Provenance-carrying data layer for the Kenneth French library, FRED and Bank of Canada:
  immutable content-addressed raw snapshots, schema and quality checks, cross-source FX
  verification, and an exchange-calendar audit.
* Causal daily backtest engine: truncated read-only history, mandatory execution lag ≥ 1, drifting
  holdings, exact fixed-point transaction costs, an independent risk-veto engine, and fail-closed
  data gaps.
* Baselines: cash, buy-and-hold, equal weight, cross-sectional momentum, naive historical-mean
  ranking, and a trend filter.
* Statistics: stationary bootstrap, PSR/DSR, Newey–West, Holm, information coefficients, cost
  stress, break-even cost, and Diebold–Mariano tests.
* Probabilistic forecasting: Gaussian and Student-t predictive distributions with CRPS, log
  score, PIT and coverage; EWMA variance; purged walk-forward fitting.
* Portfolio estimators: Ledoit–Wolf shrinkage, minimum variance, growth-optimal (Kelly). None is
  validated by experiment yet.
* Governance:
  - committed preregistrations and run manifests (git commit, data hashes, environment);
  - a holdout-access ledger written before results;
  - a synthetic-data preflight before any access, so a crash cannot consume a holdout;
  - mechanical acceptance criteria.

## Current findings (2026-12-04): no edge has been established
| Experiment | Decision | One line |
|---|---|---|
| EXP-0001 industry momentum vs equal weight | retain for research | +2.1%/yr after 1999, but p = 0.094 and DSR = 0.47: not distinguishable from zero |
| EXP-0002 market trend filter | retain for research | Shallower drawdowns, but −2.8%/yr growth after 2007 and a lower Sharpe |
| EXP-0003 20-day predictive distributions | F1, F2 retain for research | Volatility-scaled forecasts beat a constant model decisively but are miscalibrated; momentum adds nothing after 1999 |

The passive baselines were not beaten with statistical confidence. Details:
[research/RESEARCH_LOG.md](research/RESEARCH_LOG.md) and
[research/EXPERIMENTS.md](research/EXPERIMENTS.md).

## Data limitations (read before interpreting anything)
The research universe consists of academic industry portfolios. They are **not tradable**
instruments. Canadian-listed securities are not covered yet. See
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
