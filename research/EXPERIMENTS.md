# Experiment registry

Every experiment is preregistered in `research/preregistrations/<ID>.yaml` and committed before
evaluation. The runner refuses to run if any of these hold:
- the preregistration is uncommitted;
- code or configs are dirty;
- the ledger is uncommitted;
- the imported code is not the repository's own.

Before recording an access, it runs a full preflight on synthetic returns. It then appends to
`research/holdout_ledger.jsonl` *before* computing results, and writes
`research/results/<ID>/<run_id>/{report.md,results.json,manifest.json}`. Large per-day artifacts go
to the git-ignored `artifacts/`.

## Search budget (all configurations ever evaluated on real data, for multiple-testing honesty)
| Experiment | Configurations | Running total |
|---|---|---|
| EXP-0001 | 10: the primary, 8 sensitivity variants and a naive baseline, plus benchmarks | 10 |
| EXP-0002 | 4: the primary and 3 sensitivity variants, plus benchmarks | 14 |
| EXP-0003 | 3 forecast models (F0, F1, F2); 4 DM comparisons per period | 17 |
| EXP-0004 | 0 on real data so far (preregistered 24 configurations; run blocked on licensed data) | 17 |

## Index
| ID | Title | Preregistered (commit) | Confirmatory run | Decision |
|---|---|---|---|---|
| EXP-0001 | Industry momentum, top 3 of 12 vs EW | 9e61f40; amended af66c90 | 20261204T184642Z-fd7751ed | **retain for research** (A1, A6 fail) |
| EXP-0002 | Trend filter on the US market vs buy-and-hold | 9e61f40; amended af66c90 | 20261204T185040Z-7b590363 | **retain for research** (B2, B3 fail) |
| EXP-0003 | 20-session predictive distributions (EWMA-t, momentum location) | af66c90; amended 8e64917 | 20261204T185742Z-5c232148 | **F1 retain; F2 retain** (C2, C3 fail) |
| EXP-0004 | Execution-aware hold / wait / buy / trim / exit, scored by the filled outcome | this commit | none: **blocked** on licensed OHLC + quote data | pending; synthetic behaviour checks only |

Reproducibility re-runs of all three use the same code and seeds. They are recorded in the ledger
as holdout reuse and labelled `HOLDOUT_REUSED` (not confirmatory). Their comparison with the
confirmatory runs is in docs/VALIDATION_REPORT.md.

Full records live in the preregistration files: ID, date, author, hypothesis, rationale,
literature, data, splits, metrics, thresholds, costs, seeds and amendments. Results, manifests,
uncertainty and caveats are in each run directory. Interpretation and next falsification tests
are in research/RESEARCH_LOG.md.

## Deviations log
| Date (UTC) | Experiment | Deviation | Effect |
|---|---|---|---|
| 2026-12-04 | EXP-0001/0002 | Pre-run amendments, made after audit 1 and before any real-data evaluation, are listed in-file. Their `date_utc` (18:55Z) is forward-dated; git commit af66c90 (18:46:19Z) is authoritative and precedes both runs. | None on results. A governance warning now flags such timestamps. |
| 2026-12-04 | EXP-0003 | Pre-run amendments after audit 2: F2 intercept; whole label inside its period; common-sample effective pre_test start (about 1938); NaN-local labels; runner preflight. | Changes the F2 estimator, made before any evaluation. |
| 2026-12-04 | EXP-0003 | The first report showed only the coverage component of C2, which was inside its band, though C2 failed on PIT deviation. Display fixed in d200ed3; criterion logic unchanged. | Presentation only. |
| 2026-12-04 | all | Reproducibility re-runs were made through the governed runner. | Each is recorded as holdout reuse. |
