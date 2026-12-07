# AXIOM — Adaptive Quantitative Intelligence and Optimization Machine

A reproducible, auditable quantitative research engine for an individual Canadian investor.
**Research / paper mode only. It cannot place orders.** Nothing here is investment advice, and
no method guarantees profits. Holding cash and passive portfolios are legitimate outcomes.

Governing specifications:
- [CLAUDE.md](CLAUDE.md): the Foldmark product brief and build order.
- [reference/AXIOM_ORIGINAL.md](reference/AXIOM_ORIGINAL.md): the original AXIOM research mandate and safety controls, which still apply.
- [docs/AXIOM_BUILD_SPEC.md](docs/AXIOM_BUILD_SPEC.md): the gates E0–E3, P1–P3.

Current evidence: [docs/VALIDATION_REPORT.md](docs/VALIDATION_REPORT.md) and [docs/GATES.md](docs/GATES.md).

## Quick start
```bash
uv sync                      # locked dependencies (uv.lock)
scripts/verify.sh            # offline: lint, types, tests, fixture, backtest, scan, acceptance, replay
uv run pytest -q             # synthetic, deterministic test suite
```

Engine slice on the SYNTHETIC fixture (no network, keys or broker; writes only to a ledger you name
or a temporary one):
```bash
uv run axiom fixture verify                       # manifest hashes + byte-exact regeneration
uv run axiom scan --session 40                    # universe counts, forecasts, reason codes
uv run axiom backtest                             # cash / buy-and-hold / equal weight / momentum
uv run axiom acceptance --db /tmp/e1.sqlite --explain   # E1 known answers (refuses an existing file)
uv run axiom replay --db /tmp/e1.sqlite           # verify hash chain, replay, reconcile snapshots
uv run axiom explain --db /tmp/e1.sqlite --decision dec-…
```

Foldmark on localhost (SYNTHETIC fixture, simulated money; loopback only). One background
process serves the app, the Practice API and the background engine together:
```bash
scripts/foldmark.sh start      # builds the web app if missing or stale, then http://127.0.0.1:8787
scripts/foldmark.sh status     # engine heartbeat, ledger integrity, job counts
scripts/foldmark.sh logs -f    # follow the server log
scripts/foldmark.sh stop
```
Open http://127.0.0.1:8787 and sign in with any email address. Codes are not emailed: use **Open
demo inbox** on the verification screen; the local mailbox exists only when `FOLDMARK_ENV=demo`.
Building the app needs Node 22 and npm (`npm ci` runs on first start). Demo data lives in
`var/foldmark-demo` and survives restarts. To start over, stop the server and delete that
directory. The background engine runs each session's jobs (forecasts, then rules), catches them up
after a crash, plays the market clock when you turn on autoplay, and halts all writes if a ledger
or forecast integrity check fails. `uv run axiom serve` runs the same server in the foreground.
The client is in [apps/mobile](apps/mobile/README.md). `scripts/e2e_mobile.sh` drives the web build
through the whole journey in headless Chromium.

Public demo hosting (operator-approved; Render free plan): `render.yaml` and `Dockerfile` build one
container that serves the same app with `FOLDMARK_PUBLIC_DEMO=1`. In Render, choose **New →
Blueprint**, pick this repository and deploy. Data resets whenever the container restarts.

Forecast records (E3; illustrative fixture model, not validated):
```bash
uv run axiom forecast --show 40   # 1/5/20-session distributions, scores, calibration, recompute check
```

Real-data research (needs network):
```bash
uv run axiom ingest          # download free data into the immutable raw store (needs network)
uv run axiom integrity       # cross-source integrity audit -> docs/DATA_INTEGRITY.md
uv run axiom verify-raw      # re-hash raw snapshots
uv run axiom run EXP-0001    # run a committed preregistered experiment (records holdout access)
```

## What exists (M0–M2 gates met; M3 started; Foldmark E0–E1 and P1 web met, E3 partial, on the fixture)
* Foldmark engine slice (`src/axiom/execution/`): Decimal-cent ledger with a hash chain and
  restart reconciliation, a paper simulator, a policy gate rerun at execution, a drift-rebalance
  rule and an illustrative momentum scan. Status by gate: [docs/GATES.md](docs/GATES.md).
* Foldmark Practice API (`src/axiom/api/`): email-code sign-in, sample portfolio, deterministic
  chat, versioned rule consent, review-first proposals, pause, orders and journal, over the same
  engine.
* Foldmark mobile client (`apps/mobile/`, Expo): Today, Ask, Portfolio and Agent, plus rule
  consent, proposal review and receipts. Its web build is exercised end to end against the API.
* E3 forecast records and calendar jobs (`execution/forecast.py`, `execution/jobs.py`): stored,
  hash-checked 1-, 5- and 20-session predictive distributions with quantiles, scored once their
  outcome exists. Session jobs run once each and survive a crash or restart without a duplicate
  effect. A background engine in the server (`api/worker.py`) catches them up and runs autoplay.
  The forecast model is illustrative and drives no orders.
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
