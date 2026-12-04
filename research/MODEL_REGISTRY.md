# Model registry

States: `research` → `validated` → `paper` → `approved_live` → `retired`.
- Promotion requires preregistered evidence, independent review and, for live, recorded human
  authorisation.
- Research entries cannot influence proposals.
- **No model is validated or eligible for paper trading as of 2026-12-04.**

| Model / rule | Version | State | Evidence | Notes |
|---|---|---|---|---|
| CrossSectionalMomentum (industry, L12 S0 K3) | 0.1.0 | research | EXP-0001: +2.10%/yr vs EW 1999–2026, p 0.094, DSR 0.475 | Not significant; IC decayed from 0.096 to 0.041 |
| TrendFilter (US market, L12) | 0.1.0 | research | EXP-0002: MDD ratio 0.742; −2.79%/yr growth 2007–2026 | Drawdown overlay at an uncertain, probably negative growth cost |
| F1 EWMA-t (λ 0.94, ν 5), 20-session | 0.1.0 | research | EXP-0003: beats constant Gaussian (p 0.0001); PIT dev 0.041 fails calibration | Shape mis-specified (exploratory); see H-R5 |
| F2 EWMA-t + momentum location | 0.1.0 | research | EXP-0003: no improvement after 1999 (p 0.80) | Null economic evidence |
| EqualWeight / BuyAndHold / Cash | 0.1.0 | baseline | — | Benchmarks only |
| HistoricalMeanRanking (naive signal) | 0.1.0 | baseline | EXP-0001: −0.40%/yr vs EW | Naive comparator |
| growth_optimal (fractional Kelly) | 0.1.0 | research | unit tests only | Known limitation: `fraction` is applied after cost-aware optimisation |
