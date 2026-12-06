# Foldmark design reference

Foldmark is the mobile product. The visual direction is the original editorial desktop design carried into the approved mobile redesign. The approved phone screens have ivory paper, plum ink, a contrasting editorial serif, a red folded-ribbon mark, and occasional linocut or folded-paper art. Use this direction across sign-in, learning, portfolio, agent, receipts, and empty states.

## Find the right references

| Series | Use | Overview |
|---|---|---|
| `mockups/mobile-onboarding/` | Sign in, sign up, verification, learning and first practice rebalance | `contact-sheets/mobile-onboarding.jpg` |
| `mockups/mobile-core/` | Today, Ask, Forecast, Agent, review, journal and portfolio | `contact-sheets/mobile-core.jpg` |
| `mockups/mobile-functions/` | Portfolio exploration, rule comparison, costs, cash, execution and reporting | `contact-sheets/mobile-functions.jpg` |
| `mockups/desktop/` | Original Foldmark art direction and responsive layout reference | `contact-sheets/desktop.jpg` |

Open `SCREEN_INDEX.csv` to look up exact paths, then inspect one or two individual reference images when implementing a screen. The mobile series governs phone layout. The desktop series supplies original visual design and desktop functional references. Each screenshot is a visual example with simulated figures. Backend arithmetic, labels, data availability, user consent, and navigation state govern the implementation. Icon and text variations across images should be unified in actual components.

## Color, type and materials

| Token | Value | Use |
|---|---|---|
| Paper | `#F7F3EA` | App canvas |
| Ink | `#29232D` | Main text and data |
| Plum | `#73293D` | Primary actions and active tab |
| Ribbon | `#A83D32` | Brand mark and sparse emphasis |
| Moss | `#546550` | Supporting state and paper accent |
| Biscuit | `#E9DECE` | Receipts and a selected group of settings |
| Rule | `#D9D0C0` | Thin divider and inset border |

Use a high-contrast editorial serif in the Instrument Serif or Baskervville direction for section headlines and occasional prominent numbers. Pair it with a restrained humanist sans such as Instrument Sans for controls, body and navigation. Verify font rights, weights, dynamic scaling and legibility before bundling any fonts. Use tabular figures for data tables and right align amounts. Preserve at least 44-point touch targets, screen-reader labels, logical focus order, and text for important states. Use a small set of purposeful art placements. App content should stay readable at large Dynamic Type sizes.

`brand/foldmark-mark.svg`, `brand/foldmark-wordmark.svg`, and `brand/foldmark-app-icon.svg` are editable redraws based on the reference artwork. The wordmark uses editable type and a fallback font stack. Its PNG preview uses a locally available serif. The resulting SVGs are reference assets for the first build. Preserve the red ribbon, title-case Foldmark wordmark, and breathing room in the header. No other brand or font package is included.

## What to honor when implementing

- Keep Today, Ask, Portfolio and Agent in stable reach. Use Practice, view-only and any authorized future mode consistently. Display genuine source and timestamp information, pending states and failure recovery.
- Turn a beginner's chat message into one intelligible draft rule with a preview. Present review-first and automatic Practice as real choices. Put explicit activation and pause actions in reach.
- Put numbers into visible receipts with currency, estimated vs actual status and sources. Mark synthetic and illustrative outputs. Keep “What changed?”, “Why did it act or hold?” and “What can I do now?” apparent on the page.
- Start with the mobile onboarding flow and its first paper decision after AXIOM's core service is ready. Add the other functions only when their backend inputs exist. Use the original interfaces as direction for layouts and components; each screen remains a reference.
