# Architecture (as built, M0–M1)

```
configs/           data catalog, research defaults, risk-limit template (versioned)
src/axiom/
  data/            schemas (provenance contract), providers (french, fred, boc, http),
                   calendar (XNYS/XTSE via exchange_calendars), validation, integrity, datasets
  storage/         raw_store: content-addressed immutable raw snapshots + manifests
  features/        returns: causal trailing returns, realised volatility
  portfolio/       rules: Cash, BuyAndHold, EqualWeight, CrossSectionalMomentum,
                   HistoricalMeanRanking (naive), TrendFilter
  risk/            engine: deterministic veto over target weights (versioned limits)
  backtest/        engine (causal daily simulator), costs, metrics
  stats/           stationary bootstrap, PSR/DSR, Newey–West, Holm, OLS-HAC, Spearman
  experiments/     governance (prereg integrity, holdout ledger, env manifest), market
                   (research data assembly, CAD conversion), xs_momentum, trend, report, runner
  cli.py           axiom ingest | integrity | verify-raw | run <EXP-ID>
research/          preregistrations/ (committed before runs), results/ (tracked reports),
                   holdout_ledger.jsonl (append-only), RESEARCH_LOG, EXPERIMENTS, MODEL_REGISTRY
docs/              this file, foundations, data sources, risk policy, literature, integrity,
                   validation report, roadmap
data/, artifacts/  git-ignored local data and run outputs
```

## Data flow
`ingest` → raw bytes (sha256) → parse + validate (CRITICAL issues mark the dataset failed; loaders
refuse failed datasets) → normalized long parquet with provenance → `load_panel` (wide) →
`build_research_data` (industries + derived market + cash) → `run_backtest(strategy)` with the
risk engine in the loop → `analyze` (metrics, tests, criteria) → report + manifest + ledger.

## Authority boundaries
* Strategies see only `HistoryView` (truncated, read-only); they cannot see the future, FX, or
  limits.
* The risk engine sees only target weights, data freshness and limits.
* The runner refuses uncommitted preregistrations and (unless explicitly overridden and recorded)
  uncommitted code; it records every test-period access before computing results.
* There is no execution/broker module. `agents/`, `execution/`, `monitoring/`, `regimes/`,
  `forecasting/` and `alpha/` are intentionally empty placeholders for later milestones.

## Deviations from the CLAUDE.md suggested stack
* pandas (not Polars/DuckDB) for M1: smaller surface, statsmodels-compatible; the datasets are
  ~1M rows. Revisit when the universe grows (M4).
* No scheduler/daemon: nothing runs continuously. Ingestion and experiments are manual CLI runs.
