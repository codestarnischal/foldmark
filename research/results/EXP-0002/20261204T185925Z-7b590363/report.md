# EXP-0002 results — Absolute (time-series) momentum trend filter on the US value-weighted market

* Run id: `20261204T185925Z-7b590363`  
* Git commit: `d200ed3c96aa68b34a8cfeee49cb1e7bcc5bee74`  
* Preregistration sha256: `7b5903639ca51ac4af12b042150de7f8152a988ea1fa658dad6e430515bdb9a6` (committed 2026-12-04T18:46:19+00:00)  
* Data: ff_ind12_daily `d11f87b42f30` CRSP_202609; ff_factors_daily `96c23b88e651` CRSP_202609; ff_factors_monthly `b03d39e4bb25` CRSP_202609; fx `51f999688613` fred_dexcaus  
* Holdout: prior accesses of this experiment's test period = 1; preregistration changed since first access = False  
* Governance warnings: ['PREREG_TIMESTAMP_AFTER_COMMIT: amendments[0].date_utc=2026-12-04T18:55:00Z is later than the commit that froze the preregistration (2026-12-04T18:46:19+00:00); git time is authoritative', 'HOLDOUT_REUSED: test period previously evaluated 1 time(s) by this experiment; not confirmatory', "TEST_DATA_PREVIOUSLY_VIEWED: the same datasets over an overlapping test period were evaluated earlier by ['EXP-0001', 'EXP-0003'] (different hypotheses)"]

**All market data are historical research proxies (Kenneth French portfolios), not tradable instruments. Simulated results; no real orders. Costs are modelled assumptions.**

## Decision: **RETAIN FOR RESEARCH**

| criterion | value | threshold | result |
|---|---|---|---|
| B1 | 0.7422 | <= 0.75 | PASS |
| B2 | -0.0821 | > -0.02 | FAIL |
| B3 | -0.0699 | >= 0 | FAIL |
| B4 | 0.5664 | <= 0.75 | PASS |
| B5 | 3 of 3 | >= 2 of 3 | PASS |

## Primary hypothesis

H2: Over the post-publication period (2007-01-01..2026-09-30), holding the US value-weighted market only when its trailing 12-month total return exceeds the trailing 12-month T-bill return (otherwise T-bills), evaluated monthly with next-session execution and 10 bp one-way costs, (a) reduces the maximum drawdown by at least 25% relative to buy-and-hold, (b) does not lower annualised log growth by more than 2 percentage points (non-inferiority, bootstrap lower 95% bound), and (c) has a Sharpe ratio at least that of buy-and-hold.

## Performance — post publication (USD)

Period 2007-01-03 → 2026-09-30 (4967 sessions)

| metric | primary | market_vw_buy_and_hold | cash |
|---|---|---|---|
| CAGR | 7.99% | 11.04% | 1.53% |
| Ann. log growth | 7.69% | 10.47% | 1.52% |
| Ann. vol | 15.28% | 19.87% | 0.12% |
| Sharpe (vs T-bill) | 0.480 | 0.550 | n/a |
| Sortino | 0.659 | 0.769 | n/a |
| Max drawdown | -40.58% | -54.68% | 0.00% |
| Calmar | 0.197 | 0.202 | n/a |
| CVaR95 daily | -2.43% | -3.07% | 0.00% |
| CVaR95 monthly | -7.86% | -9.86% | 0.00% |
| Worst month | -13.27% | -17.14% | 0.00% |
| Turnover / yr (buys+sells) | 0.911 | 0.000 | 0.000 |
| Cost drag / yr | 0.09% | 0.00% | 0.00% |
| Avg exposure | 79.75% | 100.00% | 0.00% |
| Active log growth vs bench | -2.79% | n/a | n/a |
| Tracking error | 12.72% | n/a | n/a |
| Information ratio | -0.283 | n/a | n/a |
| Alpha (monthly OLS, ann.) | 0.93% | n/a | n/a |
| Alpha t (NW3) | 0.385 | n/a | n/a |
| Beta | 0.588 | n/a | n/a |

## Performance — pre publication (USD)

Period 1928-03-01 → 2006-12-29 (20872 sessions)

| metric | primary | market_vw_buy_and_hold | cash |
|---|---|---|---|
| CAGR | 9.51% | 9.93% | 3.73% |
| Ann. log growth | 9.08% | 9.47% | 3.67% |
| Ann. vol | 11.79% | 16.93% | 0.20% |
| Sharpe (vs T-bill) | 0.519 | 0.428 | -0.090 |
| Sortino | 0.702 | 0.605 | -0.123 |
| Max drawdown | -47.55% | -83.95% | -0.09% |
| Calmar | 0.200 | 0.118 | 41.502 |
| CVaR95 daily | -1.79% | -2.47% | 0.00% |
| CVaR95 monthly | -8.29% | -12.21% | -0.00% |
| Worst month | -22.62% | -29.09% | -0.06% |
| Turnover / yr (buys+sells) | 0.911 | 0.000 | 0.000 |
| Cost drag / yr | 0.45% | 0.00% | 0.00% |
| Avg exposure | 68.02% | 100.00% | 0.00% |
| Active log growth vs bench | -0.39% | n/a | n/a |
| Tracking error | 12.18% | n/a | n/a |
| Information ratio | -0.092 | n/a | n/a |
| Alpha (monthly OLS, ann.) | 2.89% | n/a | n/a |
| Alpha t (NW3) | 2.583 | n/a | n/a |
| Beta | 0.439 | n/a | n/a |

## Statistical tests

* post_pub_active_bootstrap: ann. active log growth -2.79%, 95% CI [-8.21%, 3.07%], one-sided p 0.8375 (stationary bootstrap, block 63, B=10000)
* pre_pub_active_bootstrap: ann. active log growth -0.39%, 95% CI [-3.44%, 2.68%], one-sided p 0.5944 (stationary bootstrap, block 63, B=10000)

## Preregistered family (no post-hoc selection)

| config | post_pub_mdd_ratio | pre_pub_mdd_ratio | post_pub_active_log_growth | pre_pub_active_log_growth | post_pub_sharpe | post_pub_avg_exposure | n_switches_total |
|---|---|---|---|---|---|---|---|
| primary | 0.7422 | 0.5664 | -0.0279 | -0.0039 | 0.4803 | 0.7975 | 90 |
| trend_L6 | 0.7182 | 0.7147 | -0.0390 | -0.0196 | 0.4303 | 0.7512 | 170 |
| trend_L8 | 0.7225 | 0.6377 | -0.0284 | -0.0042 | 0.4981 | 0.7737 | 134 |
| trend_L10 | 0.4483 | 0.5539 | -0.0113 | 0.0006 | 0.6415 | 0.7814 | 108 |

## Cost sensitivity (annualised active log growth vs comparator)

| scenario | post-pub | pre-pub |
|---|---|---|
| x0.0 | -2.70% | 0.06% |
| x2.0 | -2.88% | -0.84% |
| x5.0 | -3.15% | -2.18% |
| x1.0 | -2.79% | -0.39% |
## CAD-denominated view (USD assets in a USD account, marked in CAD)

FX: FRED DEXCAUS snapshot `51f999688613`; forward-filled sessions: 152. Sharpe/Sortino here use a zero risk-free rate (no CAD T-bill series ingested yet).

Period 2007-01-03 → 2026-09-30 (4967 sessions)

| metric | primary | market_vw_buy_and_hold | cash_usd_tbills |
|---|---|---|---|
| CAGR | 9.08% | 12.16% | 2.56% |
| Ann. log growth | 8.69% | 11.48% | 2.52% |
| Ann. vol | 15.96% | 19.23% | 8.69% |
| Sharpe (zero rf) | 0.625 | 0.693 | 0.334 |
| Sortino (zero rf) | 0.880 | 0.998 | 0.481 |
| Max drawdown | -33.85% | -45.80% | -27.15% |
| Calmar | 0.268 | 0.266 | 0.094 |
| CVaR95 daily | -2.38% | -2.84% | -1.23% |
| CVaR95 monthly | -6.77% | -7.15% | -4.86% |
| Worst month | -8.67% | -9.51% | -8.23% |

## Caveats

* Post-publication data are first accessed by this project in this run but are not prospectively unseen (the researcher knows the 2008 and 2020 drawdowns occurred).
* French portfolios are research proxies.
* Daily French returns are rounded to 0.01%; RF switched source in 2024-06 (Ibbotson → ICE BofA).
* Pre-1999 costs assume trading underlying stocks (no ETFs existed); treat as hypothetical.
* Taxes are excluded: no Canadian capital-gains, US withholding on dividends (15% treaty rate outside registered accounts / RRSP exemption), or account-type effects are modelled. Results are pre-tax gross of account fees.
* FX conversion costs are excluded: the CAD view marks a USD account in CAD at the daily FRED DEXCAUS rate (H.10 noon buying rate in New York) and assumes no CAD<->USD conversions (no conversion spread or Norbert's gambit).
* French industry portfolios are not directly tradable; no tradable-instrument tracking error, borrow, or capacity effects are modelled.
