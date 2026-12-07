# Architecture (as built: M0–M2 research stack, Foldmark E0–E1 engine slice, P1 service, E3 records and jobs)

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
  execution/       Foldmark E1 paper engine (SYNTHETIC fixture; no broker adapter exists):
                   money (Decimal cents, currencies, ticks, FX), fixtures (deterministic
                   point-in-time market stream + manifest), state (pure event fold, invariants),
                   ledger (SQLite append-only hash chain, idempotency, snapshots, reconcile),
                   policy (veto gate at proposal and execution), engine (simulator: next-event
                   fills, participation cap, T+1 settlement, FX fee, plans), decisions (drift
                   rule, momentum scan with reason codes), acceptance, fixture_backtest,
                   forecast (E3: fixture-empirical-v1 distributions, append-only hashed store,
                   scoring at maturity, recompute verification), jobs (once-per-session job
                   table with leases, retries and crash takeover)
  api/             Foldmark Practice API (FastAPI, loopback demo): config, store (users, email
                   codes, sessions, rule drafts, demo clock; SQLite), chat (deterministic intent
                   parser), service (typed facts over the engine; calendar jobs, autoplay,
                   integrity halt), worker (background engine thread), app (routes, auth,
                   errors; serves the built web client at /)
  cli.py           axiom ingest | integrity | verify-raw | run <EXP-ID> | fixture verify|regenerate
                   | scan | backtest | acceptance | replay | explain | forecast | serve
apps/mobile/       Foldmark Expo client (React Native; web build served by `axiom serve`)
scripts/           verify.sh, e2e_mobile.sh, foldmark.sh (localhost start/stop/status/logs)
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
* There is no broker module and no live order route. `execution/` simulates fills from fixture
  price events only; the ledger's mode type has no LIVE member, so a live account cannot be
  opened or replayed. `agents/`, `monitoring/`, `regimes/` and `alpha/` are empty placeholders.
* Every ledger write goes through `PracticeEngine._commit` → `Ledger.append`, which applies the
  pure fold first and rolls back the whole command if any invariant fails. Policy is re-run at the
  simulated execution boundary, so pause, consent changes and expiry bind open orders. Every
  command first processes simulator events already due, so the ledger stays in time order.
* The API acts only on the authenticated caller's own Practice account; another user's drafts,
  decisions and orders return 404. Chat is parsed deterministically into read-only queries or
  rule drafts; a draft changes nothing until a separate `confirm: true` consent call. No LLM is
  called, and no route reaches a broker, places a live order or reads broker credentials.
* The background engine (`api/worker.py`) and the API share one lock in `FoldmarkService`, so
  every account operation is serialised. The worker can do only what a signed-in user's own
  commands can do: run that session's jobs and, for a user who turned it on, advance that user's
  demo clock. It writes forecasts to `engine.sqlite`, which holds no account data. A failed ledger
  or forecast integrity check (at start-up and every 30 s) halts every write until an operator
  investigates.
* Forecast reads are cut at the caller's own demo session. A user never receives a forecast
  recorded after their session, or a score whose outcome lies after it, even if another user's
  clock is further ahead. `fixture-empirical-v1` is on no policy allowlist, so it cannot drive an
  order.

## Deviations from the original brief's suggested stack (reference/AXIOM_ORIGINAL.md)
* pandas (not Polars/DuckDB) for M1: smaller surface, statsmodels-compatible; the datasets are
  ~1M rows. Revisit when the universe grows (M4).
* No scheduler/daemon: nothing runs continuously. Ingestion and experiments are manual CLI runs.
