# synthetic_market_v1: SYNTHETIC fixture

**Synthetic data. It validates engine behaviour (ledger, simulator, policy, decisions) and is not
evidence about any real market or strategy.** Instruments, prices, volumes and FX are invented.

- **Calendar:** 65 weekday sessions from 2026-01-05 to 2026-04-07. Two shared TSX/NYSE holidays fall
  in the window and are skipped: 2026-02-16 (Family Day / Presidents' Day) and 2026-04-03 (Good
  Friday).
- **Times:**
  - Closes are at 16:00 America/Toronto, converted to UTC (the DST change on 2026-03-08 is
    handled).
  - Bars become available 15 minutes after the close.
  - USDCAD is observed at 16:30 ET and available at 16:45 ET.
  - Decisions are made at 17:00 ET.
- **Price paths:**

  | Instrument | Currency | Close at session s |
  |---|---|---|
  | `syn:us-broad` (SAMPLE-US) | USD | 16.00 |
  | `syn:ca-broad` (SAMPLE-CA, fractional) | CAD | 25.00 |
  | `syn:alpha` | CAD | 10.00 (s ≤ 15); 10.00 + 0.10·(s−15) (s ≤ 40); 12.50 + 0.01·(s−40) after |
  | `syn:beta` | CAD | 20.00 (s ≤ 20); 20.00 + 0.50·(s−20) (s ≤ 37). **No bars after s37: stale.** |
  | `syn:gamma` | CAD | 15.00 (s ≤ 20); 15.00 + 0.01·(s−20) after (15.20 at s40, 15.40 at s60) |
  | `syn:thin` | CAD | 8.00, volume 100 (for partial fills) |
  | `syn:delta` | CAD | in the instrument master, but no bars |

  USDCAD is 1.2500. Volume is 500,000 except THIN.
- **Generation:** `axiom.execution.fixtures` generates the data files deterministically.
  `MANIFEST.json` pins the sha256 of every file. `axiom fixture verify` checks the hashes and
  that regeneration is byte-identical.
- **Expected outcomes:** `expected.yaml` holds the hand-computed outcomes for the E1 acceptance
  run.
