# Roadmap and milestone gates

Gate evidence lives in docs/VALIDATION_REPORT.md (research milestones M0–M6, from
reference/AXIOM_ORIGINAL.md) and docs/GATES.md (Foldmark gates E0–E3, P1–P3, from
docs/AXIOM_BUILD_SPEC.md). A milestone is not complete because files exist.

| Milestone | Status | Evidence / blocker |
|---|---|---|
| M0 Bootstrap & audit | **gate met** | VALIDATION_REPORT §M0 |
| M1 Data→baseline slice | **gate met** | VALIDATION_REPORT §M1: real French/FRED/BoC data, causal engine, baselines, costs, accounting, reports; 108 tests; no known critical leakage after two independent audits |
| M2 Scientific backtesting | **gate met, with stated limits** | VALIDATION_REPORT §M2: preregistered confirmatory runs with artifacts, reproducibility re-runs, two independent leakage reviews, cost stress, bootstrap/DSR/Holm/HAC. Limits: PBO/CSCV and SPA not implemented (no model selected over a large grid yet); research proxies are not tradable |
| M3 Probabilistic modelling & allocation | started | EXP-0003: F1 beats the constant baseline but fails calibration. Covariance, min-variance and Kelly code exist but are unvalidated by experiment. Gate **not** met |
| M4 Surveillance & agents | not started | |
| M5 Prospective paper trading | not started | Needs tradable data (ETF prices), a user-agreed paper risk policy, and a model that passes its preregistered criteria (none does) |
| M6 Live manual workflow | not authorised | Requires explicit user approval |

## Next highest-value tasks (ordered)
0. **Status after Session 1.** No strategy or model has passed its preregistered criteria, and
   the passive baselines were not beaten with confidence. The French 1999–2026 period is spent
   as a holdout. The next real evidence must come from new data: tradable instruments
   (prospective) or other markets.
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
| H-R5 | (From the exploratory EXP-0003 diagnosis.) For 20-session sums, an EWMA-scaled Gaussian, or a Student-t with ν fitted only on pre-1999 PIT, is calibrated (PIT dev ≤ 0.03) without losing log score vs F1 | PIT dev > 0.03 or log score below F1. **1999–2026 is already viewed, so a confirmatory test needs prospective data** |
