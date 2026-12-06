# Mathematical foundations and conventions

Status labels: **[implemented]** code + tests exist; **[planned]** specified, not built;
**[hypothesis]** research direction, unvalidated.

## 1. Returns, wealth and time

* Sessions `t = 1..T` are exchange sessions (NYSE; Saturday sessions existed until 1952-05-24).
* `r_{i,t}` = simple total return of instrument `i` from close `t-1` to close `t`, including
  reinvested distributions (Kenneth French portfolios). Log return `ℓ_{i,t} = log(1 + r_{i,t})`.
* Cash return `r^f_t` is the simple per-session T-bill return (French `RF`: the daily rate that
  compounds over the month's sessions to the 1-month T-bill return; known at the start of the
  month).
* Wealth `V_t = Σ_i h_{i,t} + c_t` where `h` are position values and `c` cash. Between trades
  `h_{i,t} = h_{i,t-1}(1 + r_{i,t})`, `c_t = c_{t-1}(1 + r^f_t)` — weights drift **[implemented]**.
* Annualisation uses the *observed* sessions per year `q = (n-1) / (Δdays/365.25)`; a period of
  `n` daily returns covers `n/q` years. CAGR `= (V_end/V_start)^{q/n} − 1`; annualised log growth
  `= q · mean(ℓ)` **[implemented]**.

## 2. Information sets and execution (leakage control)

`F_t` = all data with `available_at ≤ close_t`. A rule observed at decision session `d` receives
only rows `≤ d` (read-only arrays; no reference to the full dataset) **[implemented]**. Orders
fill at the close of session `e = d + ℓ`, `ℓ ≥ 1` (enforced). The day-`e` return accrues to the
*old* holdings. Monthly decisions occur at the last *scheduled* session of each complete month
(scheduled exchange calendars are public in advance). A property test rewrites all data after a
cut date and asserts identical decisions and wealth up to the cut, for every rule **[implemented]**.

## 3. Transaction costs

One-way proportional cost `k_t` (fraction of traded notional) plus optional fixed fee `f` per
traded instrument (in units of initial wealth). When rebalancing pre-trade value `V` with holdings
`h` to target weights `w` (`Σw ≤ 1`, `w ≥ 0`), post-cost wealth `V'` solves

    V' = V − k Σ_i |w_i V' − h_i| − f · n_trades,

a contraction (`k Σ w < 1`) solved by fixed-point iteration, so post-trade weights equal `w`
exactly and cash never goes negative **[implemented, tested against closed forms]**.
Turnover is reported as `Σ_i |Δh_i| / V` (buys + sells). Costs are charged once (never both as a
return haircut and as a fee).

## 4. Currency

AXIOM's base currency is CAD. USD assets are assumed held in a USD account (no repeated
conversions); CAD returns are `(1 + r^{USD}_t)·X_t/X_{t−1} − 1` with `X` = CAD per USD (FRED
DEXCAUS, New York noon). FX is used for **reporting only**; H.10 data are published weekly, so FX
must never enter a decision without an availability lag **[implemented]**. One initial CAD→USD
conversion cost is common to all compared rules and omitted from relative comparisons.

## 5. Statistical inference **[implemented]**

* **Active log growth** `d_t = ℓ^S_t − ℓ^B_t`; annualised `q·mean(d)`. This is the quantity
  aligned with the geometric-growth objective.
* **Stationary bootstrap** (Politis & Romano 1994): geometric block lengths with preregistered
  mean `b`; circular wrap. One-sided p-value for `H0: E[d] ≤ 0` from the centred bootstrap
  distribution: `p = (1 + #{ d̄* − d̄ ≥ d̄ }) / (B + 1)`; percentile CI for `E[d]`.
* **Probabilistic Sharpe ratio**: with per-period `SR`, sample size `n`, skewness `γ3`, raw
  kurtosis `γ4`: `PSR(SR*) = Φ( (SR − SR*)·sqrt(n−1) / sqrt(1 − γ3 SR + (γ4−1)/4 SR²) )`.
* **Deflated Sharpe ratio** (Bailey & López de Prado 2014): `SR* = SR0 = sqrt(V[SR_n])·((1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(Ne)))`,
  `γ` = Euler–Mascheroni, `N` = number of configurations in the preregistered family and
  `V[SR_n]` their cross-sectional variance. (Formula form verified via secondary restatements;
  see docs/LITERATURE.md.)
* **Newey–West** HAC (Bartlett kernel) for IC means and regression alphas; **Holm–Bonferroni**
  across each preregistered family.
* **Information coefficient**: monthly Spearman correlation between the signal at decision `d`
  and the realised return from execution `e(d)` to the next execution `e(d+1)` (non-overlapping).

## 6. Objective (target, not yet implemented)

The long-run objective (reference/AXIOM_ORIGINAL.md §4) is robust expected log growth
`max_w inf_{Q∈U_t} E_Q[log(1 + wᵀR − C_t(w, w_prev))]` with explicit cash. Current baselines
are evaluated *ex post* on realised log growth; distributional forecasts, ambiguity sets and the
optimiser are **[planned]** (M3). Positivity of `1 + wᵀR − C` is guaranteed for long-only,
unlevered portfolios because each `R_i > −1` and costs are a bounded fraction of wealth.

## 7. Research directions **[hypothesis]**

Listed in docs/ROADMAP.md with falsification criteria; none is claimed novel or effective.
