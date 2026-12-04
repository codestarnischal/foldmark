# Roadmap and milestone gates

Gate evidence lives in docs/VALIDATION_REPORT.md. A milestone is not complete because files exist.

| Milestone | Status | Evidence / blocker |
|---|---|---|
| M0 Bootstrap & audit | see VALIDATION_REPORT | skeleton, locked deps (uv.lock), configs, docs, tests |
| M1 Data→baseline slice | see VALIDATION_REPORT | real data (French/FRED/BoC), causal features, baselines, costs, accounting, reports |
| M2 Scientific backtesting | partial | preregistration + ledger, bootstrap, DSR, Holm, cost stress, break-even, benchmarks done; walk-forward model fitting, purged CV, PBO/CSCV, SPA not yet needed (no fitted models) |
| M3 Probabilistic modelling & allocation | not started | |
| M4 Surveillance & agents | not started | |
| M5 Prospective paper trading | not started | needs tradable data (ETF prices) and a user-agreed paper risk policy |
| M6 Live manual workflow | not authorised | requires explicit user approval |

## Next highest-value tasks (ordered)
1. **Tradable-instrument data.** Obtain licence-clean daily adjusted prices + distributions for
   sector/broad ETFs (e.g. Tiingo free tier with the user's own key; verify terms) and map French
   industries to ETFs; measure tracking error of proxies. Unblocks M5 design.
2. **Canadian coverage.** Identify a free, licence-clean source for TSX ETFs (XIU, XIC, ZCN…) and a
   CAD T-bill daily series (BoC weekly T-bill yields exist in Valet: `TBILL_ALL` group).
3. **M3 forecasting baselines.** Predictive distributions for 1/5/20-day industry returns:
   (a) zero-excess / historical-mean Gaussian, (b) EWMA-volatility Student-t, (c) regularised
   regression on momentum/reversal/volatility features. Evaluate with log score, CRPS, PIT
   histograms and interval coverage under walk-forward fitting with purging/embargo.
4. **Covariance & allocation baselines.** Ledoit–Wolf shrinkage, minimum variance, inverse-vol,
   risk parity, fractional Kelly on shrunk estimates; compare by realised log growth net of costs.
5. **Purged walk-forward + CSCV/PBO** once any model has fitted parameters.

## Research hypotheses (not discoveries; each needs preregistration)
| ID | Hypothesis | Falsification criterion |
|---|---|---|
| H-R1 | Filtered (causal) volatility-regime probabilities from a 2-state Gaussian HMM on market returns improve the log score of 20-day market return forecasts vs EWMA-t | Walk-forward mean log-score difference ≤ 0 or bootstrap p ≥ 0.05 |
| H-R2 | Signal-reliability weighting (down-weighting momentum when its trailing IC is low/negative) improves industry-momentum active growth vs the static rule | Active log growth vs static ≤ 0 post-holdout; DSR ≤ 0.95 |
| H-R3 | Volatility-scaled momentum (Daniel & Moskowitz-style) reduces drawdown of industry momentum without lowering log growth | MDD ratio > 0.9 or growth lower by > 1 pp |
| H-R4 | Spectral (random-matrix-filtered) correlation estimates improve minimum-variance out-of-sample variance vs Ledoit–Wolf | Realised variance ratio ≥ 1 |
