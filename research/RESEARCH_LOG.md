# Research log (chronological, append-only)

## 2026-12-04 — Session 1 (M0/M1 bootstrap)

**Environment.** Empty workspace; Python 3.13, 4 CPUs, no GPU. Network egress is allow-listed:
the user approved adding fred.stlouisfed.org, www.bankofcanada.ca and mba.tuck.dartmouth.edu.
Stooq was requested and then removed (see below).

**Decisions made without explicit user guidance** (all reversible):
1. *Data source.* Stooq answered with a JavaScript bot-verification page. Circumventing it would
   violate CLAUDE.md §5, so it was dropped. Yahoo was not used (terms). The primary research data
   is the Kenneth French Data Library: survivorship-free, 100 years, includes dividends, but
   **not tradable** — industry portfolios stand in for sector ETFs.
2. *User-Agent.* Dartmouth rejected one custom UA string and FRED timed out on custom UAs. Both
   accept the requests library's default UA, which is what we send: it truthfully names the client.
3. *Universe.* The 12 value-weighted US industries are the primary universe; 10/17/30/48 are
   ingested for later robustness work. Canadian-listed instruments are **not covered** (no
   licence-clean free source found yet).
4. *Investor framing.* CAD investor holding USD assets in a USD account. FX is used for
   reporting only.
5. *Execution.* Decide at the month-end close and fill at the next session's close (lag 1).
   One-way cost is 50 bp before 1999 (hypothetical stock trading; no sector ETFs) and 10 bp from
   1999 (ETF era).
6. *Stack.* pandas rather than Polars/DuckDB for M1 (rationale in ARCHITECTURE.md).

**Data integrity (verified):** see docs/DATA_INTEGRITY.md.
- 9,254 data sessions match the XNYS calendar exactly since 1990.
- DEXCAUS vs BoC noon: p99 relative difference 0.07%.
- Compounded daily vs provider monthly returns: p99 absolute difference 0.10%.

**Literature check** (subagent; doi.org blocked, so statuses are V/S/U): docs/LITERATURE.md.
Moskowitz & Grinblatt's finding that industry momentum is strongest at one month changed the
EXP-0001 primary signal to 12-0 before any evaluation.

**Preregistration.** EXP-0001 and EXP-0002 were committed in 9e61f40 before any strategy was
evaluated on real data.

**Independent pre-run audit.** An adversarial auditor subagent reviewed the code before the first
real-data evaluation. Findings and fixes are recorded below.

**Pre-run audit 1 (backtest engine, statistics, experiments, governance).** All CRITICAL and
MAJOR findings were fixed before any real-data evaluation (commit af66c90). Each has a
regression test (`tests/unit/test_audit_regressions.py`, `tests/integration/test_experiments_synthetic.py`).
- *Thresholds.* Fractional thresholds (0.6667 for "2 of 3" and "6 of 9") rejected the very
  case they were meant to accept, because of floating-point error. They are now integer counts.
- *Decision rules.* The coded rules did not match the preregistered text:
  - EXP-0001 returned "retain" when only A4 failed.
  - EXP-0002 returned "retain" when only B5 failed.
  - They are now implemented literally, and truth-table tests pin them to the text.
- *Governance gaps:*
  - the runner did not verify that it imported the repository's own code (code-root check added);
  - the holdout ledger could be uncommitted between runs (the runner now refuses);
  - accesses by *other* experiments to overlapping test data were not recorded (they now
    produce a warning in the ledger and report).
- *Ambiguity.* The A1 p-value type (unadjusted or Holm) was ambiguous; it is now pinned.
- *Fixed-fee stress.* The fee was in units of 1928 capital, so it vanished by 1999. It now
  restarts at each period start.
- *Cash.* Daily French RF is rounded to 0.01%/day, which is up to about 1 pp/yr of error. Cash
  is now built from monthly RF, spread geometrically over each month's sessions.
- *Minor:*
  - max drawdown ignored a loss on a period's first session;
  - HistoryView arrays exposed later rows via `.base`, so they are now copies;
  - BuyAndHold held state, so its trade-once logic moved into the engine (a regression test
    then caught the engine never setting `filled_once`);
  - the IC Newey–West lag now comes from the spec;
  - the B2 bound type is pinned;
  - the lockfile is included in the dirty-code check.

## 2026-12-04 — Session 1 (continued): confirmatory runs

All three runs used committed code and preregistrations. Each holdout access was recorded before
its results existed. Decisions are the literal preregistered rules. No run was repeated to obtain
a different answer.

### EXP-0001: industry momentum (run 20261204T184642Z, commit af66c90). Decision: retain for research
- **Primary rule (L12/S0/K3) vs EW-12, 1999–2026:**
  - active log growth **+2.10%/yr**, 95% CI [−0.99%, +5.29%], one-sided p **0.094** (A1 FAIL);
  - DSR **0.475** for N = 10 configurations (A6 FAIL).
- **Pre-1999:** +1.81%/yr, CI [0.18%, 3.47%], p 0.016 (A2 pass).
- **Costs:** break-even one-way cost is 50.4 bp (A3 pass).
- **Family:** 6 of 9 variants positive (A5 pass). One variant, L6/S1, has unadjusted p 0.038
  but Holm p 0.38 and negative pre-1999 growth. It is not selected: that would be post hoc.
- **Rank IC:** mean 0.096 (NW t 7.4) before 1999 and 0.041 (t 1.9) after. The signal appears
  to have roughly halved.
- **Interpretation (verified numbers, cautious reading):**
  - the evidence is consistent with a weak, decayed industry-momentum premium that cannot be
    distinguished from zero after costs at the preregistered confidence;
  - the passive EW baseline is not beaten with statistical confidence;
  - nothing is promoted.
- **Observation:** in the fixed-fee stress, active growth (2.69%) exceeds the zero-cost case
  (2.62%). The EW comparator pays 12 flat fees every month because it has no tolerance band.
  This is a property of the comparator, not an edge.

### EXP-0002: market trend filter (run 20261204T185040Z, commit 38c43e2). Decision: retain for research
- **2007–2026:**
  - MDD ratio **0.742**, which passes B1 (≤ 0.75) by a small margin;
  - active log growth **−2.79%/yr**, CI [−8.21%, +3.07%], so non-inferiority fails (B2);
  - Sharpe 0.480 vs 0.550 (B3 FAIL).
- **1928–2006:** MDD ratio 0.566 (B4 pass), and Sharpe was higher than buy-and-hold (0.52 vs
  0.43).
- **Interpretation:** the overlay reduces drawdowns, but post-2007 the growth cost is probably
  negative and the uncertainty is wide. Fast V-shaped recoveries (2009, 2020) whipsaw a monthly
  12-month filter. The L10 variant looked better post-2007, but choosing it now would be
  selection on the test period, so it is not chosen.
- **Ledger:** records the overlap with EXP-0001's earlier access to 1999–2026 market data.

### Pre-run audit 2 (forecasting path, before EXP-0003)
An independent auditor subagent checked the code on synthetic data only, plus the session dates
of the real data.
- **CRITICAL:** the runner read `statistics.bootstrap.seed` *after* the ledger write.
  - EXP-0003 has no bootstrap section, so its first run would have recorded a holdout access,
    crashed, and lost the confirmatory run.
  - Fix: before any access is recorded, the runner now runs the whole pipeline (analysis,
    rendering, JSON and parquet serialisation) on synthetic returns placed on the real calendar,
    and fails closed. Preflight timings: EXP-0001 73 s, EXP-0002 9 s, EXP-0003 0.8 s.
  - The preflight also caught a renderer crash introduced while fixing a minor finding.
- **MAJOR:** F2's location dropped the fitted intercept of its walk-forward regression.
  - Since μ_hist already contains β·E[m], F2 was biased by about −β·m̄ and lost about 20% of its
    true CRPS gain on synthetic data.
  - Fixed, and recorded as an EXP-0003 amendment before the run.
- **Minor:**
  - one pre_test origin's label reached into 1999;
  - one missing value made all of an asset's later labels NaN (latent);
  - period metadata was dropped from `results.json`;
  - Saturday sessions;
  - fractional Kelly scales the solution after costs are optimised (documented in the code; not
    used by any experiment).
  - All but the last are fixed in 8e64917.
- **Verified correct by the auditor:**
  - no look-ahead (perturbation test);
  - Student-t and Gaussian CRPS match numerical integration to 6e-13;
  - the variance-matched t scale is right;
  - DM sign conventions;
  - the decision rules;
  - Ledoit–Wolf and min-variance match reference implementations.

### EXP-0003: 20-session predictive distributions (run 20261204T185742Z, commit 8e64917)
Decision: **F1 retain for research; F2 retain for research.**
- **C1 pass.** On 1999–2026 (348 non-overlapping origins × 13 assets), EWMA-t (F1) beats the
  constant Gaussian (F0) on log score by +0.107 per forecast (NW t 3.67, p 0.0001). CRPS
  improves too (p 0.0005).
- **C2 fail.** F1 is not calibrated enough: 90% coverage 0.878 is inside [0.87, 0.93], but the
  PIT max deviation is **0.041 > 0.03**.
  - The first report showed only the coverage number for C2. The display now shows both parts
    (d200ed3).
- **Momentum location (F2) adds nothing after 1999:**
  - CRPS change −0.000043 (worse), p 0.80, so C3 fails;
  - pre-1999 +0.000087 (t 1.27), so C4 passes;
  - the fitted β falls from 0.023 to 0.008 over the refits;
  - "retain" is the literal rule result (exactly one of C3/C4 passes). The economic evidence
    for F2 is null.
- **Pre-1999:** F1 badly under-covers (90% interval covers 77.1%). F1 beats F0 on CRPS (p 0.0001)
  but not on log score (p 0.26).
- **Exploratory diagnosis (post hoc, after viewing test data; not a finding):**
  - The test-period under-coverage at 50/80/90% (43.8/76.0/87.8%) is almost exactly what a
    variance-matched t5 interval gives when the standardised outcome is Gaussian: predicted
    42.6/74.7/88.1% (computed analytically, scipy).
  - At 98% the observed 97.7% is below the predicted 99.1%, so some excess tail remains.
  - Reading: the EWMA *variance* is roughly right, but ν = 5 is a daily-return tail parameter.
    Sums of 20 daily returns are much closer to Gaussian.
  - This motivates hypothesis H-R5 (ROADMAP). Its confirmatory test needs data not yet seen,
    because 1999–2026 has now been viewed for these models.

### Deviation: forward-dated amendment timestamps
The `amendments[].date_utc` fields of EXP-0001/0002 say 18:55:00Z. That time is later than both
the commit that froze them (af66c90, 18:46:19Z) and the runs (18:46:42Z and 18:50:40Z). It was a
forward-dated estimate written before the commit; the authoritative time is git's.
- The amendments are in af66c90, which precedes both ledger entries, so they did precede the runs.
- The files were not edited after the runs, because that would change their hashes.
- The runner now warns when a self-reported prereg time is later than its commit
  (`PREREG_TIMESTAMP_AFTER_COMMIT`).
- The EXP-0003 amendment time (18:57:05Z) was taken from the clock and precedes its commit
  (18:57:40Z).

### What remains unseen
The 1999–2026 period of the French 12-industry data has now been evaluated by three
experiments, plus recorded reproducibility re-runs. **It is no longer a holdout for any
hypothesis about these assets.** New confirmatory evidence needs prospective data (M5) or
data released after the 2026-09 vintage.

## 2026-12-06 — Foldmark build kit integrated
The user supplied the Foldmark build kit and asked for it to be executed.
- Root `CLAUDE.md` is now the Foldmark product brief.
- The original AXIOM brief, which was the previous root `CLAUDE.md`, is preserved byte-identically
  at `reference/AXIOM_ORIGINAL.md` (sha256 `bfa13e76…`). Its research mandate and execution limits
  still apply.
- **Entries above this one, and the frozen preregistrations and results, cite "CLAUDE.md §N".**
  Those citations mean `reference/AXIOM_ORIGINAL.md §N`.
- Work continues on branch `foldmark/e1-engine-slice`, with gates as in `docs/AXIOM_BUILD_SPEC.md`.

## 2026-12-06 — Foldmark E0/E1 engine slice (SYNTHETIC fixture)
Built `src/axiom/execution/` with these parts:
- typed Decimal money;
- a deterministic point-in-time fixture `synthetic_market_v1`, with a manifest and byte-exact
  regeneration;
- an event-sourced SQLite ledger: hash chain, idempotency per (tenant, mode), snapshots, and
  reconciliation on load;
- a paper simulator;
- a policy gate that runs at proposal and again at execution;
- a drift-rebalance rule and an illustrative momentum scan.

Results:
- E1 acceptance compares the ledger with values hand-computed in `expected.yaml`: 47/47 checks pass.
- `scripts/verify.sh` passes offline.
- Gate status is in docs/GATES.md.

**This is behaviour evidence only.** The fixture prices are invented. `fixture-momentum-v1` is not
a validated model, and the policy allowlist blocks it on real data.

Decisions and corrections made while building, all before the fixture's first commit:
- **Reason codes.** The first scan labelled flat instruments COST_EXCEEDS_EDGE even when their
  cost was 0. That was misleading. It is now split:
  - EDGE_BELOW_MINIMUM: no sufficient edge even before costs;
  - COST_EXCEEDS_EDGE: positive edge before costs that costs remove.
- **Fixture gamma.** The fixture had no genuine cost-exceeds-edge case for an unheld instrument.
  `syn:gamma` now drifts +0.01/session after s20, and its values were hand-computed:
  - at s40, gross 0.001333 and net −0.001467;
  - at s60, gross 0.001316 and net −0.001484.
- **Defects found by self-review and tests, then fixed:**
  - A bar with zero fill capacity made `advance` loop until its guard. It is now recorded as an
    audit-only NO_FILL event, and the next event is used.
  - A rejected, expired or cancelled buy leg left its plan ACTIVE indefinitely. The plan now
    FAILS, and the proceeds stay as cash.
  - Resuming did not run waiting plan legs until the next `advance` deadline. Resume now advances
    plans at the resume time.
  - ACCOUNT_OPENED now validates the mode inside the fold. The ledger already refused LIVE.
  - `plan_status` reported WAITING_SETTLEMENT after settlement. It now reports PAUSED_WAITING or
    WAITING_BUY_SUBMISSION.
- **A test expectation of mine was wrong.** I expected the buy-and-hold fixture backtest to end
  at 0.999. The engine pays costs out of traded wealth, so the exact value is 1/1.001 = 0.999001,
  and the test now uses that. The engine was not changed.

## 2026-12-06 — Independent review of the E1 engine; P1 service

An adversarial review of `src/axiom/execution/` by a subagent that had not written it found 14
defects: 3 critical, 5 major and 6 minor, plus notes. Each was reproduced with a script before
being fixed. The findings, fixes and regression tests are listed in docs/GATES.md under
"Independent review". The most serious were:
- a CAD→USD conversion formula that created money, and was accepted by the ledger because the
  ledger's own check used the same wrong formula;
- an `advance` that could loop forever;
- a cached-state mutation that made every restart fail closed.

**Lesson recorded.** The E1 acceptance run passed 47/47 while all three were present. Its
scenarios never converted CAD to USD, never left an order with nothing to fill, and never read a
missing currency bucket. Known-answer acceptance is necessary but not sufficient. The review's
reproductions are now permanent tests.

**Fixture change before first commit.** 2026-04-03 (Good Friday, TSX and NYSE closed) was missing
from the calendar. It is now a holiday. Sessions 63–64 move to 2026-04-06/07; no expected value
references them, and `axiom fixture verify` passes on the regenerated manifest.

**P1 service.** `src/axiom/api/` is a FastAPI service over the same engine:
- email-code authentication with a local demo mailbox;
- a deterministic chat parser;
- versioned rule drafts with a diff and explicit confirmation;
- review-first and automatic Practice rules;
- proposals that expire at the next close and are vetoed if the account changed;
- a per-user demo clock;
- journal and decision explanations.

It runs on loopback only (`uv run axiom serve`). `tests/integration/test_api.py` has 15 tests.

**P1 client.** `apps/mobile` is an Expo app (React Native, with react-native-web for the browser).
`scripts/e2e_mobile.sh` runs it end to end: it starts the API on a fresh data directory, exports
the web build, and drives the onboarding-to-receipt journey in headless Chromium with on-screen
checks. P1 is met for the web build. Native builds have not been exercised.

Problems the end-to-end run caught, all fixed:
- react-native-web ignores `accessibilityState`, so disabled buttons, selected tabs and checked
  radios were not exposed to assistive technology. They now use `disabled` and `aria-*`.
- Before the FX step, the receipt showed "Simulated costs $0.00". It now shows the labelled
  estimate until an actual cost exists.
- Pushed screens hid the tab bar.
- The chat parser rejected the design's own example ("Could $2,000 become $100,000 in a
  year?").
- `consent` committed at the clock time instead of the latest event time.

## 2026-12-07 — E3 forecast records and calendar jobs; Foldmark on one localhost origin

**Forecast records.** `fixture-empirical-v1` is specified in full in
`src/axiom/execution/forecast.py`, so every record can be recomputed byte for byte. It is a Normal
distribution on the h-session simple return (h = 1, 5, 20):
- mean: 0.1 × the trailing 20-session return × h/20;
- sd: √h × max(sd of the last 20 daily returns, 0.5%).

Records hold the inputs' date range and hash, seven quantiles, gross and after-cost expectations,
the 5% downside quantile and quality flags. Each is stored under a deterministic id with a SHA-256
hash. It is scored once its maturity session's close exists:
- realised return, z, PIT;
- mean pinball loss;
- 80% and 90% interval hits;
- NO_OUTCOME when the close is missing.

The model was not tuned to anything: the location reuses the scan's existing illustrative
momentum rule, and the 0.5% floor was fixed before any score was computed. It is on no policy
allowlist, so it cannot drive an order. The interval hit rates printed by `axiom forecast` (84.4%
for h = 1 and 87.2% for h = 20, in the 80% band) come from one invented price path with
overlapping horizons. They test the scoring code and say nothing about calibration.

**Jobs.** Each session has a `forecast:<s>` job and one `rules:<user>:<s>` job per user. Each
runs once, under a lease. Exactly-once effects rely on two things together: the claim, and job
bodies that are idempotent on their own (deterministic ids; a rule with a decision in the session
is never decided again).

**Background engine.** A thread in `axiom serve` shares the service lock with the API. It:
- catches up jobs left by a crash;
- runs per-user autoplay;
- re-verifies ledger and forecast hashes at start-up and every 30 s, halting all writes on
  failure.

`scripts/foldmark.sh` starts, stops and reports on one loopback process that serves the built web
app at `/` next to the API, so the browser app needs no API address.

**What review caught before commit:**
- `advance` moved the clock before its session's forecast job was known to have run, so a job
  still leased after a crash failed the request after a half-step. The job now runs first.
- An unexpected error in an autoplay step left autoplay on, so it would have retried every
  second. It now stops that user's autoplay and records why.
- The launcher served a stale web build from P1 because it only checked that `dist/` existed. It
  now rebuilds when the app source is newer.
- Engine times (wall clock) were printed as dates beside simulated market dates, which read as a
  contradiction. They are now shown relative to now ("checked 2 s ago").

**Not done (E3 stays partial):** forecast-driven allocation and cross-asset dependence. Both wait
for a model that passes preregistered validation on licensed data.

## 2026-12-07: EXP-0004 preregistered (execution-aware decisions); real-data run blocked

**What.** A transparent score for HOLD, BUY_NOW, BUY_WAIT (limit 0.75σ below the close, open 3
sessions), TRIM and EXIT by the incremental value of the filled outcome relative to holding, as
13 named components that can each be switched off (`src/axiom/alpha/execution_aware.py`). Limit
fill probability, fill time, entry discount and fill-conditional selection are estimated
walk-forward from past windows whose outcome was complete before the decision (purged); a touch
is not a fill (the low must trade through by 2 bps).

**Preregistration.** `research/preregistrations/EXP-0004.yaml`: hypotheses H4a (beats the
strongest simple baseline), H4b (delayed entries survive slippage) and H4c (is waiting
systematically better or worse), explicit nulls, a fixed 20-ETF CAD/USD universe, pre-test
2012–2019, test 2020–2024, one-access holdout 2025-01..2026-11, date-clustered bootstrap, Holm
corrections, 24 configurations added to the search budget, robustness list, and a frozen-forecast
prospective protocol. Literature (15 references, web-verified to abstract level) and the closest
prior work with exact differences are recorded in the file; novelty is not claimed.

**Synthetic behaviour checks (not market evidence).** `uv run axiom research eap-synthetic`,
seed 11, 1,079 non-overlapping 10-session decisions per regime, estimated forecasts:

| Regime | EAP | market | limit_always | waiting test (limit − market) |
|---|---|---|---|---|
| martingale | 0.03 bps, abstains 100% | −1.33 | −1.04 | −0.14 ± 0.81 |
| drift | 7.09, buys now 100% | 7.09 | 2.85 | −4.24 ± 0.74 |
| mean reversion | 3.09, waits 100% | 2.14 | 3.09 | +0.95 ± 0.46 |
| momentum | 3.42, buys now 95% | 3.71 | −1.49 | −5.20 ± 0.92 |

The policy recovers each known answer. With oracle forecasts on momentum, switching off the
selection term makes it wait and lose (−1.49 vs. 3.71 bps): adverse selection is the component
that stops naive patience. In momentum with estimated forecasts EAP is slightly behind the market
baseline (3.42 vs 3.71) because the uncertainty haircut makes it abstain on 5% of decisions;
that is the price of the conservative penalty and is reported, not tuned away.

**Blocked.** Real evaluation needs licensed daily OHLC, closing quotes, volume, dividends and
splits for the universe, point-in-time and including delisted funds (operator: provider choice
and contract). Nothing in this entry is evidence of a market edge.
