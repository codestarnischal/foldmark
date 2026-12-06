# Risk policy (v0 — research mode)

* **Mode:** research only. No broker connection, no order submission code exists. Live trading
  requires the user's explicit, separate authorisation and the M6 gate (reference/AXIOM_ORIGINAL.md §14).
* **Authority:** the deterministic risk engine (`axiom.risk.engine`) checks every target before
  (simulated) execution and has veto authority. It reads no forecasts. Limits are versioned YAML;
  agents may not edit live limits. If limits are unset, every target is vetoed (`LIMITS_UNSET`).
* **Representable modes:** `research`, `paper`. `live` is deliberately not representable in the
  schema.
* **Hard constraints (all modes):** long-only; gross exposure ≤ 1 (fully funded, unlevered);
  finite weights; no position in an instrument without fresh data at the decision time
  (`STALE_OR_MISSING_DATA`). A held position with a missing return halts the simulation
  (`DataGapError`) rather than guessing.
* **Research defaults** (`configs/risk.example.yaml`): max position 100%, max 50 positions —
  permissive on purpose for single-asset baselines. A paper-trading policy must set tighter
  position, sector, volatility, drawdown, liquidity and turnover limits *with the user* before M5.
* **On veto:** no trade (current holdings kept), reason codes logged. A kill switch blocks new
  risk; it does not liquidate.
* **Capital:** never inferred. Backtests use normalised wealth (1.0) and a hypothetical
  USD 100,000 notional only for fixed-fee stress tests.
* **Not yet implemented [planned M3–M4]:** volatility/ES budgets, sector and correlation limits,
  drawdown and daily-loss limits, liquidity/participation limits, FX exposure limits, stress
  tests, proposal expiry/approval binding.
