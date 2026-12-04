# Experiment registry

Every experiment is preregistered in `research/preregistrations/<ID>.yaml` and committed before
evaluation; the runner refuses uncommitted preregistrations. Each run appends to
`research/holdout_ledger.jsonl` *before* computing results and writes
`research/results/<ID>/<run_id>/{report.md,results.json,manifest.json}`.

## Search budget (all configurations ever evaluated on real data, for multiple-testing honesty)
| Experiment | Configurations | Running total |
|---|---|---|
| EXP-0001 | 10 (primary + 8 sensitivity + naive baseline) + benchmarks | 10 |
| EXP-0002 | 4 (primary + 3 sensitivity) + benchmarks | 14 |

## Index
| ID | Title | Preregistered (commit) | Runs | Decision |
|---|---|---|---|---|
| EXP-0001 | Industry momentum top-3 of 12 vs EW | 9e61f40 | pending | pending |
| EXP-0002 | Trend filter on US market vs buy-and-hold | 9e61f40 | pending | pending |

## Deviations log
(none yet)
