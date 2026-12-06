# Validation report: milestone gate evidence

Evidence for each gate in reference/AXIOM_ORIGINAL.md §14 (the original AXIOM brief), recorded with the commands that produce it. A gate is
marked met only when its evidence is reproduced here. Date: 2026-12-04. Environment: Python
3.13.18, numpy 2.5.5, pandas 3.1.2, scipy 1.18.1, dependency versions locked in `uv.lock`, Linux
container with 4 CPUs.

## How to reproduce everything
```bash
uv sync                          # locked environment
uv run axiom ingest              # raw snapshots (sha256) + normalised tables + catalog
uv run axiom verify-raw          # re-hash every raw file against its manifest
uv run axiom integrity           # docs/DATA_INTEGRITY.md
uv run pytest                    # 108 tests (offline; synthetic fixtures)
uv run ruff check src tests && uv run mypy src
uv run axiom run EXP-0001        # refuses if prereg/code/ledger uncommitted; records ledger access
```
A run is reproducible from its `manifest.json`, which records:
- the git commit and the preregistration sha256;
- the raw data snapshot ids (sha256) and provider vintage;
- the seeds, the environment, and the ledger entry.

Provider files are rebuilt monthly, so reproducing a run requires the same raw snapshot bytes:
`data/` is git-ignored and must be archived separately if needed.

## M0: bootstrap and audit. **Gate met.**
| Requirement | Evidence |
|---|---|
| Runnable project skeleton | `uv run axiom --help` lists `ingest, integrity, verify-raw, run`. There is no order-submission command, and the risk engine cannot represent a `live` mode (`RiskLimits.mode ∈ {research, paper}`). |
| Architecture and risk documents | docs/ARCHITECTURE.md, docs/RISK_POLICY.md, docs/MATHEMATICAL_FOUNDATIONS.md, docs/DATA_SOURCES.md, docs/LITERATURE.md |
| Reproducible configuration | `uv.lock` committed; configs/*.yaml; secrets excluded (.gitignore: .env, configs/risk.yaml, configs/account*.yaml) |
| Documented limitations | DATA_SOURCES (rejected sources, non-tradable proxies, survivorship/corporate actions); report caveats (taxes, FX conversion, proxies); ROADMAP |
| Actual smoke tests | `uv run pytest` gives **108 passed**. `ruff check` passes. `mypy src` reports no issues in 46 source files. `axiom ingest` fetched real data from French, FRED and BoC (snapshot ids in `data/normalized/catalog.json`). |

## M1: data-to-baseline vertical slice. **Gate met.**
| Requirement | Evidence |
|---|---|
| Legally accessible daily data | Kenneth French daily industry portfolios (1926–2026, CRSP vintage 202609), FRED DEXCAUS, BoC Valet FX. Stooq's bot challenge was not circumvented. |
| Provenance and timestamps | Immutable raw store (sha256 and HTTP headers); provenance columns; event and availability times on the XNYS calendar; `ASSUMED_AVAILABILITY` and `NOMINAL_EVENT_TIME` flags |
| Validation | docs/DATA_INTEGRITY.md: daily-to-monthly compounding p99 \|diff\| 0.00096 (PASS); DEXCAUS vs BoC noon p99 0.074% (PASS); sessions match XNYS exactly since 1990 (9,254); market inside the industry range on 100% of sessions |
| Causal features | `features/returns.py`; `test_causality_future_rows_do_not_matter` |
| Naive and simple baselines | Cash, buy-and-hold, equal weight, historical-mean ranking, cross-sectional momentum, trend filter |
| Next-feasible execution | Decision at close t, fill at close t+1. `execution_lag < 1` raises `LookaheadError` (`test_lag_zero_is_forbidden`). |
| Costs and accounting | Proportional costs by era plus a fixed fee; the post-cost wealth equation solved by fixed point; holdings drift between rebalances; engine tests in `test_engine.py` (12) |
| Reproducible reporting | `research/results/<EXP>/<run_id>/{report.md, results.json, manifest.json}` |
| End-to-end run on real data | EXP-0001, EXP-0002 and EXP-0003 confirmatory runs (below) |
| Deterministic fixtures pass | Synthetic tests: `tests/integration/*` and `tests/conftest.py` (labelled SYNTHETIC) |
| No known critical leakage | Structural safeguards (below), plus two independent audits whose critical findings were all fixed |

**Structural leakage safeguards, each tested:**
- Strategies receive a `HistoryView` truncated at the decision session. Its arrays are copies
  with no `.base` path to later rows (`test_history_view_has_no_base_reference_to_future_rows`).
- Perturbing future returns leaves past decisions unchanged, for all 8 strategies
  (`test_future_perturbation_invariance[0-7]`).
- Forecast labels and EWMA variance are causal (`test_labels_and_ewma_are_causal`). The auditor
  also ran a perturbation test across F0, F1, F2 and the β path at 12 origins and found 0 leaks.
- Purged walk-forward splits never overlap labels (`test_purged_walk_forward_has_no_label_overlap`,
  `test_overlap_detector_catches_leak`), and a session-unit assertion runs inside the EXP-0003 fit.
- A period contains an origin only if the whole label lies inside it
  (`test_period_membership_requires_label_inside_period`).

## M2: scientific backtesting. **Gate met, with stated limits.**
| Requirement | Evidence |
|---|---|
| Chronological walk-forward and purging | `stats/splits.purged_walk_forward` (expanding, purged, embargo-capable); used for the walk-forward momentum-location fit in EXP-0003 (88 refits) |
| Cost stress tests | EXP-0001/0002: cost ×0, ×0.5, ×1, ×2, ×5; fixed $9.99 fee on $100k from each period start; break-even cost by bisection (EXP-0001: 50.4 bp) |
| Statistical uncertainty | Stationary bootstrap (block 63, B = 10,000, fixed seeds) CIs and one-sided p; PSR/DSR with family N; Holm across each family; Newey–West HAC for alpha, IC and DM tests (`test_stats_metrics_risk.py`, including bootstrap size and power) |
| Preregistration | research/preregistrations/EXP-000{1,2,3}.yaml committed before evaluation; amendments only before evaluation and listed in-file |
| Holdout governance | Append-only ledger written before results, which must be committed between runs. It warns on reuse and on cross-experiment overlap. Synthetic preflight runs before any access (`test_preflight_failure_records_no_holdout_access`). |
| Benchmark comparison | Equal-weight 12, market buy-and-hold, T-bill cash; plus a naive historical-mean signal |
| Survivorship and corporate actions | docs/DATA_SOURCES.md §"Survivorship and corporate actions" (survivorship-free CRSP portfolios; delisting returns possibly missing, common to all compared rules, unquantified) |
| Reproducible out-of-sample results with artifacts | Confirmatory runs below; reproducibility re-runs compared field by field in the next section |
| Independent leakage review | Audit 1 (engine, statistics, experiments, governance) before any real-data run; audit 2 (forecasting) before EXP-0003. Findings and fixes are in research/RESEARCH_LOG.md. |
| No claims of edge unless supported | None claimed: no strategy or model passed its preregistered criteria |

**Not implemented (limits of the M2 gate):**
- PBO/CSCV and SPA/White reality check. No model has yet been selected from a large grid, and
  the family sizes are 10, 4 and 3, handled with Holm and DSR.
- Results are for research proxies, not tradable instruments.

### Confirmatory results (decision = literal preregistered rule)
| Experiment | Run | Key numbers (test period) | Decision |
|---|---|---|---|
| EXP-0001 industry momentum vs EW (1999–2026) | 20261204T184642Z-fd7751ed @ af66c90 | active log growth +2.10%/yr, CI [−0.99, 5.29], p 0.094; DSR 0.475; break-even 50 bp | retain for research |
| EXP-0002 trend filter vs buy-and-hold (2007–2026) | 20261204T185040Z-7b590363 @ 38c43e2 | MDD ratio 0.742; growth −2.79%/yr, CI [−8.21, 3.07]; Sharpe 0.48 vs 0.55 | retain for research |
| EXP-0003 forecasts (1999–2026) | 20261204T185742Z-5c232148 @ 8e64917 | F1 vs F0 log score +0.107 (p 0.0001); F1 PIT dev 0.041 (> 0.03); F2 vs F1 CRPS p 0.80 | F1 retain; F2 retain |

### Reproducibility re-runs
Each confirmatory run was repeated through the governed runner. The repeats use the same
committed code, apart from the presentation-only C2 fix (d200ed3), and the same seeds and data
snapshots. Each repeat is recorded in the ledger as a reuse and carries `HOLDOUT_REUSED`, so none
is confirmatory. Every field of `results.json` was compared
(`/tmp/claude-0/s/139464723971/scratchpad/compare_runs.py`; output verbatim):

```text
EXP-0001: 20261204T184642Z-fd7751ed vs 20261204T185959Z-fd7751ed: 752 fields (645 numeric), 0 differ
   ledger prior_accesses: 0 -> 1; rerun warnings: ['PREREG_TIMESTAMP_AFTER_COMMIT', 'HOLDOUT_REUSED', 'TEST_DATA_PREVIOUSLY_VIEWED']
EXP-0002: 20261204T185040Z-7b590363 vs 20261204T185925Z-7b590363: 287 fields (233 numeric), 0 differ
   ledger prior_accesses: 0 -> 1; rerun warnings: ['PREREG_TIMESTAMP_AFTER_COMMIT', 'HOLDOUT_REUSED', 'TEST_DATA_PREVIOUSLY_VIEWED']
EXP-0003: 20261204T185742Z-5c232148 vs 20261204T185956Z-5c232148: 517 fields (506 numeric), 3 differ: ['criteria.C2.coverage_90', 'criteria.C2.pit_max_abs_dev', 'criteria.C2.value']
   ledger prior_accesses: 0 -> 1; rerun warnings: ['HOLDOUT_REUSED', 'TEST_DATA_PREVIOUSLY_VIEWED']
```
- **EXP-0003's three differences** come from the C2 display change only. The new fields equal
  the first run's scores: coverage 0.8782051282051282 and PIT max deviation 0.04102564102564102
  in both runs, and C2 fails in both.
- **The timestamp warning behaved as intended.** `PREREG_TIMESTAMP_AFTER_COMMIT` fires for
  EXP-0001/0002, whose amendment `date_utc` is forward-dated (see the RESEARCH_LOG deviation), and
  not for EXP-0003.
- **Conclusion:** results are deterministic given commit, data snapshot and seed.

## M3: probabilistic modelling and allocation. **Gate not met.**
- **Done:**
  - predictive distributions (Gaussian and Student-t) with closed-form CRPS, log score, PIT and
    coverage;
  - EWMA variance;
  - Ledoit–Wolf shrinkage, long-only minimum variance, and a growth-optimal optimiser.
  - The auditor verified these against reference implementations.
- **Calibration test failed:** EXP-0003 F1 has PIT deviation 0.041.
- **Not yet done:** no allocation experiment; risk vetoes are verified in the engine tests but
  not yet in an allocation workflow.

## M4–M6
Not started. M6 is not authorised.
