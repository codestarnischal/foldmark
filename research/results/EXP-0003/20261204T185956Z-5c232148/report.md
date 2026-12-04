# EXP-0003 results — Probabilistic 20-session forecasts for 12 US industries + market (volatility and momentum information)

* Run id: `20261204T185956Z-5c232148`  
* Git commit: `cf1cf030c72932a22bd8304c32d16d95322d9ba7`  
* Preregistration sha256: `5c232148668dda12cf70c836be27d677c3904325201efe5672076a819925387f` (committed 2026-12-04T18:57:40+00:00)  
* Holdout prior accesses: 1  
* Governance warnings: ['HOLDOUT_REUSED: test period previously evaluated 1 time(s) by this experiment; not confirmatory', "TEST_DATA_PREVIOUSLY_VIEWED: the same datasets over an overlapping test period were evaluated earlier by ['EXP-0001', 'EXP-0002'] (different hypotheses)"]

**Research proxies (French portfolios); forecasts are evaluated out-of-sample with causal, purged estimation. No trading.**

## Decision: **F1: retain for research; F2: retain for research**

| criterion | value | threshold | result |
|---|---|---|---|
| C1 | 0.0001 | < 0.05 | PASS |
| C2 | cov90 0.8782; PIT max dev 0.0410 | in [0.87, 0.93] and PIT dev <= 0.03 | FAIL |
| C3 | 0.8013 | < 0.05 | FAIL |
| C4 | 0.0001 | > 0 | PASS |

Horizon h = 20 sessions; non-overlapping origins.

## Scores — pre_test (1938-09-30 → 1998-11-18, 785 origins × 13 assets)

| model | mean log score | mean CRPS | cov50 | cov80 | cov90 | cov98 | PIT max dev |
|---|---|---|---|---|---|---|---|
| F0_const_gaussian | 1.5515 | 0.02697 | 69.5% | 91.7% | 96.0% | 98.7% | 0.071 |
| F1_ewma_t | 1.5674 | 0.02617 | 35.9% | 63.5% | 77.1% | 93.3% | 0.103 |
| F2_ewma_t_momentum | 1.5749 | 0.02608 | 36.3% | 64.1% | 77.1% | 93.3% | 0.083 |

| comparison | mean improvement | NW t | one-sided p | origins |
|---|---|---|---|---|
| F1_vs_F0_log_score | 0.015936 | 0.65 | 0.2574 | 785 |
| F1_vs_F0_crps | 0.000799 | 3.79 | 0.0001 | 785 |
| F2_vs_F1_log_score | 0.007526 | 1.67 | 0.0473 | 785 |
| F2_vs_F1_crps | 0.000087 | 1.27 | 0.1027 | 785 |

## Scores — test (1999-01-19 → 2026-08-21, 348 origins × 13 assets)

| model | mean log score | mean CRPS | cov50 | cov80 | cov90 | cov98 | PIT max dev |
|---|---|---|---|---|---|---|---|
| F0_const_gaussian | 1.4514 | 0.03071 | 58.8% | 84.8% | 91.6% | 96.8% | 0.048 |
| F1_ewma_t | 1.5584 | 0.03005 | 43.8% | 76.0% | 87.8% | 97.7% | 0.041 |
| F2_ewma_t_momentum | 1.5572 | 0.03010 | 44.3% | 76.1% | 87.6% | 97.7% | 0.049 |

| comparison | mean improvement | NW t | one-sided p | origins |
|---|---|---|---|---|
| F1_vs_F0_log_score | 0.106962 | 3.67 | 0.0001 | 348 |
| F1_vs_F0_crps | 0.000652 | 3.28 | 0.0005 | 348 |
| F2_vs_F1_log_score | -0.001171 | -0.48 | 0.6859 | 348 |
| F2_vs_F1_crps | -0.000043 | -0.85 | 0.8013 | 348 |

Momentum location μ_hist + a + β·m (walk-forward refits: 88): β first 0.0226, last 0.0084, min 0.0084, max 0.0226; a first -0.00141, last 0.00083.

## Caveats

* The 1999-2026 period was not used to choose lambda, nu, the window or the horizon (fixed by convention a priori: RiskMetrics lambda 0.94, nu 5). It is not prospectively unseen. Note the researcher has already seen EXP-0001/0002 results for 1999-2026 strategy returns (not forecast scores) before this experiment runs, if those run first.
* Scores evaluate forecasts of a research-proxy index (not a tradable instrument); a forecasting improvement is not by itself evidence of an economically exploitable edge.
* All models are scored on a common (origin, asset) sample where F0, F1 and F2 are all defined, so the effective first pre-test origin is later than the preregistered start (F2 needs its minimum training origins); the actual span is shown in each heading. An origin belongs to a period only if its whole label lies inside the period.
* NYSE traded on Saturdays until 1952: before then a 20-session horizon and the EWMA decay span fewer calendar days than after.
