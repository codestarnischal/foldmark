# EXP-0001 results — Cross-sectional industry momentum, long-only top-K of 12 US value-weighted industries

* Run id: `20261204T185959Z-fd7751ed`  
* Git commit: `fe570a5b25307cf840cc6a473196894facd722f1`  
* Preregistration sha256: `fd7751ed6103132b2d10e2751104b94751013a1b45d39d00555f15e38b14f71a` (committed 2026-12-04T18:46:19+00:00)  
* Data: ff_ind12_daily `d11f87b42f30` CRSP_202609; ff_factors_daily `96c23b88e651` CRSP_202609; ff_factors_monthly `b03d39e4bb25` CRSP_202609; fx `51f999688613` fred_dexcaus  
* Holdout: prior accesses of this experiment's test period = 1; preregistration changed since first access = False  
* Governance warnings: ['PREREG_TIMESTAMP_AFTER_COMMIT: amendments[0].date_utc=2026-12-04T18:55:00Z is later than the commit that froze the preregistration (2026-12-04T18:46:19+00:00); git time is authoritative', 'HOLDOUT_REUSED: test period previously evaluated 1 time(s) by this experiment; not confirmatory', "TEST_DATA_PREVIOUSLY_VIEWED: the same datasets over an overlapping test period were evaluated earlier by ['EXP-0002', 'EXP-0003'] (different hypotheses)"]

**All market data are historical research proxies (Kenneth French portfolios), not tradable instruments. Simulated results; no real orders. Costs are modelled assumptions.**

## Decision: **RETAIN FOR RESEARCH**

| criterion | value | threshold | result |
|---|---|---|---|
| A1 | 0.0940 | < 0.05 (unadjusted_primary) | FAIL |
| A2 | 0.0181 | > 0 | PASS |
| A3 | 50.3540 | >= 25.0 bp | PASS |
| A4 | 0.0769 | >= -0.1 | PASS |
| A5 | 6 of 9 | >= 6 of 9 | PASS |
| A6 | 0.4750 | > 0.95 | FAIL |

## Primary hypothesis

H1: Over the post-publication period (1999-01-01..2026-09-30), the primary rule (rank 12 value-weighted US industry portfolios by trailing 12-month total return including the most recent month; hold the top 3 equally weighted; rebalance monthly; execute at the next session's close; 10 bp one-way costs) has a higher annualised log growth rate than the equal-weighted 12-industry portfolio rebalanced on the same schedule with the same execution and cost model.

## Performance — post publication (USD)

Period 1999-01-04 → 2026-09-30 (6978 sessions)

| metric | primary | equal_weight_12 | market_vw_buy_and_hold | cash |
|---|---|---|---|---|
| CAGR | 11.42% | 9.11% | 9.05% | 2.02% |
| Ann. log growth | 10.81% | 8.71% | 8.67% | 2.00% |
| Ann. vol | 19.31% | 18.21% | 19.43% | 0.13% |
| Sharpe (vs T-bill) | 0.553 | 0.460 | 0.440 | n/a |
| Sortino | 0.773 | 0.645 | 0.620 | n/a |
| Max drawdown | -46.53% | -54.22% | -54.68% | 0.00% |
| Calmar | 0.245 | 0.168 | 0.166 | n/a |
| CVaR95 daily | -2.87% | -2.74% | -2.91% | 0.00% |
| CVaR95 monthly | -9.63% | -9.51% | -9.73% | 0.00% |
| Worst month | -14.82% | -17.81% | -17.14% | 0.00% |
| Turnover / yr (buys+sells) | 5.516 | 0.318 | 0.000 | 0.000 |
| Cost drag / yr | 0.55% | 0.03% | 0.00% | 0.00% |
| Avg exposure | 100.00% | 100.00% | 100.00% | 0.00% |
| Active log growth vs bench | 2.10% | n/a | n/a | n/a |
| Tracking error | 9.44% | n/a | n/a | n/a |
| Information ratio | 0.245 | n/a | n/a | n/a |
| Alpha (monthly OLS, ann.) | 2.96% | n/a | n/a | n/a |
| Alpha t (NW3) | 2.005 | n/a | n/a | n/a |
| Beta | 0.922 | n/a | n/a | n/a |

## Performance — pre publication (USD)

Period 1928-03-01 → 1998-12-31 (18861 sessions)

| metric | primary | equal_weight_12 | market_vw_buy_and_hold | cash |
|---|---|---|---|---|
| CAGR | 13.07% | 11.05% | 10.59% | 3.79% |
| Ann. log growth | 12.29% | 10.48% | 10.07% | 3.72% |
| Ann. vol | 17.42% | 16.64% | 16.77% | 0.21% |
| Sharpe (vs T-bill) | 0.580 | 0.489 | 0.462 | -0.095 |
| Sortino | 0.804 | 0.694 | 0.652 | -0.130 |
| Max drawdown | -76.58% | -83.80% | -83.95% | -0.09% |
| Calmar | 0.171 | 0.132 | 0.126 | 42.121 |
| CVaR95 daily | -2.55% | -2.42% | -2.45% | -0.00% |
| CVaR95 monthly | -12.41% | -12.53% | -12.54% | -0.00% |
| Worst month | -28.51% | -30.35% | -29.09% | -0.06% |
| Turnover / yr (buys+sells) | 4.616 | 0.256 | 0.000 | 0.000 |
| Cost drag / yr | 2.31% | 0.13% | 0.00% | 0.00% |
| Avg exposure | 100.00% | 100.00% | 100.00% | 0.00% |
| Active log growth vs bench | 1.81% | n/a | n/a | n/a |
| Tracking error | 6.21% | n/a | n/a | n/a |
| Information ratio | 0.314 | n/a | n/a | n/a |
| Alpha (monthly OLS, ann.) | 2.47% | n/a | n/a | n/a |
| Alpha t (NW3) | 2.881 | n/a | n/a | n/a |
| Beta | 0.930 | n/a | n/a | n/a |

## Statistical tests

* T1_post_pub: ann. active log growth 2.10%, 95% CI [-0.99%, 5.29%], one-sided p 0.0940 (stationary bootstrap, block 63, B=10000)
* T2_pre_pub: ann. active log growth 1.81%, 95% CI [0.18%, 3.47%], one-sided p 0.0158 (stationary bootstrap, block 63, B=10000)
* T3_dsr: per-period SR 0.0154, SR0 0.0162, PSR(>0) 0.901, DSR 0.475 (N=10, skew -0.25, kurt 7.4)
* IC (pre_publication): mean 0.0961, NW t 7.44, months 850, share>0 58.7%
* IC (post_publication): mean 0.0407, NW t 1.89, months 331, share>0 53.5%

## Preregistered family (no post-hoc selection)

| config | post-pub active log growth | 95% CI | p | p (Holm) | pre-pub active | post-pub turnover/yr |
|---|---|---|---|---|---|---|
| primary | 2.10% | [-0.99%, 5.29%] | 0.0940 | 0.8459 | 1.81% | 5.52 |
| xsmom_L1_S0_K3 | -1.49% | [-4.63%, 1.80%] | 0.8246 | 1.0000 | -3.96% | 17.40 |
| xsmom_L3_S0_K3 | -0.91% | [-4.02%, 2.28%] | 0.7148 | 1.0000 | -1.32% | 10.08 |
| xsmom_L3_S1_K3 | -0.46% | [-3.66%, 2.75%] | 0.6134 | 1.0000 | -4.66% | 10.18 |
| xsmom_L6_S0_K3 | 0.96% | [-2.09%, 4.09%] | 0.2677 | 1.0000 | -0.32% | 7.41 |
| xsmom_L6_S1_K3 | 2.67% | [-0.23%, 5.60%] | 0.0384 | 0.3840 | -2.66% | 7.46 |
| xsmom_L12_S1_K3 | 1.07% | [-2.00%, 4.14%] | 0.2471 | 1.0000 | -0.00% | 5.58 |
| xsmom_L12_S0_K2 | 2.48% | [-1.96%, 7.13%] | 0.1405 | 0.9834 | 1.58% | 6.04 |
| xsmom_L12_S0_K4 | 1.67% | [-0.91%, 4.18%] | 0.0994 | 0.8459 | 1.25% | 4.56 |
| histmean_K3 | -0.40% | [-3.17%, 2.34%] | 0.6158 | 1.0000 | -1.28% | 1.11 |

## Cost sensitivity (annualised active log growth vs comparator)

| scenario | post-pub | pre-pub |
|---|---|---|
| x0.0 | 2.62% | 4.00% |
| x0.5 | 2.36% | 2.90% |
| x2.0 | 1.58% | -0.38% |
| x5.0 | 0.02% | -7.02% |
| x1.0 | 2.10% | 1.81% |
| fixed_fee_from_period_start | 2.69% | 2.22% |

Break-even flat one-way cost (post-pub): **50.4 bp**

## CAD-denominated view (USD assets in a USD account, marked in CAD)

FX: FRED DEXCAUS snapshot `51f999688613`; forward-filled sessions: 152. Sharpe/Sortino here use a zero risk-free rate (no CAD T-bill series ingested yet).

Period 1999-01-04 → 2026-09-30 (6978 sessions)

| metric | primary | equal_weight_12 | market_vw_buy_and_hold | cash_usd_tbills |
|---|---|---|---|---|
| CAGR | 11.11% | 8.80% | 8.74% | 1.73% |
| Ann. log growth | 10.53% | 8.43% | 8.38% | 1.72% |
| Ann. vol | 19.17% | 17.97% | 19.25% | 8.27% |
| Sharpe (zero rf) | 0.645 | 0.559 | 0.532 | 0.249 |
| Sortino (zero rf) | 0.923 | 0.804 | 0.765 | 0.357 |
| Max drawdown | -35.73% | -44.70% | -53.28% | -33.74% |
| Calmar | 0.311 | 0.197 | 0.164 | 0.051 |
| CVaR95 daily | -2.75% | -2.59% | -2.77% | -1.16% |
| CVaR95 monthly | -7.61% | -7.08% | -7.47% | -4.54% |
| Worst month | -12.91% | -10.96% | -9.73% | -8.23% |

## Caveats

* The post-publication period has not been evaluated by this project before this run, but it is NOT prospectively unseen: published research and the researcher's general knowledge cover it. Only M5 prospective paper trading provides genuinely unseen data.
* A tradable proxy of each industry portfolio (e.g. a sector ETF) is observable at each session close; French portfolios are research proxies, not tradable instruments. Industry membership uses SIC codes assigned each June (point-in-time); delisting returns may be missing in daily files (affects all rules similarly).
* Daily French returns are rounded to 0.01%; RF switched source in 2024-06 (Ibbotson → ICE BofA).
* Pre-1999 costs assume trading underlying stocks (no ETFs existed); treat as hypothetical.
* Taxes are excluded: no Canadian capital-gains, US withholding on dividends (15% treaty rate outside registered accounts / RRSP exemption), or account-type effects are modelled. Results are pre-tax gross of account fees.
* FX conversion costs are excluded: the CAD view marks a USD account in CAD at the daily FRED DEXCAUS rate (H.10 noon buying rate in New York) and assumes no CAD<->USD conversions (no conversion spread or Norbert's gambit).
* French industry portfolios are not directly tradable; no tradable-instrument tracking error, borrow, or capacity effects are modelled.
