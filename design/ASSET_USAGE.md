# Foldmark artwork: where each handoff asset is used

Source: `foldmark-assets.zip`, embedded in `Foldmark_Visual_Handoff.pdf` (received 2026-12-07).
The files are copied into `apps/mobile/assets/` without changes. The intended placement of each
one is in `design/ASSET_PLACEMENT.csv`, which is copied from the same bundle. This file records
what the web app does with each asset and why.

## Brand

| File | Used in | Notes |
|---|---|---|
| `brand/foldmark-wordmark.png` (950 × 250) | Header of every screen; sign-in | The bundle README names the PNG as the consistent fallback. The SVG wordmark sets its text in a font stack, and this machine has none of the intended serifs, so the PNG is drawn instead. The image is labelled "Foldmark" for screen readers (`data-testid="brand-wordmark"`). |
| `brand/foldmark-wordmark.svg` | Not drawn | Kept as the editable source. |
| `brand/foldmark-mark.svg` | The ribbon beside each Ask answer, compact states | Native builds draw the same ribbon from coloured bands, because React Native's `Image` does not render SVG. |
| `brand/foldmark-app-icon.svg` | `assets/icon.png`, `assets/android-icon-foreground.png` | Rendered to PNG in headless Chromium at 1,024 px; the Android foreground drops the square background so the adaptive-icon mask supplies it. |
| `brand/foldmark-mark.svg` | `assets/favicon.png` (48 px), `assets/splash-icon.png` (512 px) | The ribbon alone, as the handoff asks for favicons and compact states. The e2e journey checks that the page's favicon link loads. |

## Artwork

Eight of the sixteen frames have a matching screen in this build and are placed there. Each is
decorative (`aria-hidden`). It sits in a box with the frame's own aspect ratio, so the layout keeps
its space while the image loads. The e2e journey waits until every placed frame has decoded before
it takes a screenshot, and it fails if fewer than eight distinct frames were seen.

| File | Screen | Placement as built |
|---|---|---|
| `auth-paper-fold.svg` | Sign-in | Desktop: left column under the headline, bleeding to the column edge; the email-code form is on the right. Phone and tablet: below the headline, ahead of the email field. |
| `verification-fold-line.svg` | Verify email | A slim mark between the instructions and the code field. |
| `sample-leaf-boat.svg` | Choose a start | Between the explanation and **Use a sample portfolio**. |
| `today-river-linocut.svg` | Today | Desktop: right of the decision and its action, with the ledger strip below both. Phone: below the summary and before the ledger. Replaced by the plum band while Practice is paused. |
| `agent-pause-fold.svg` | Agent and Today, only while paused | Inside a full-width plum band (`#3A1C32`), as the placement file asks ("only when the agent is blocked, paused or waiting"). |
| `trade-cost-globe.svg` | Proposal review | A small secondary illustration below the cost lines. |
| `cash-paper-fold.svg` | Portfolio, Cash | Beside the Cash heading, away from the settlement amounts. |
| `portfolio-access-fold.svg` | Portfolio, Broker connection | Beside the view-only connection copy. Connection state stays in text ("Not connected", "Off"). |

Eight frames are **not used**, because the screen they illustrate does not exist in this build. A
picture with no working screen behind it would suggest a feature that is not there.

| File | Intended screen | Why it is not shown |
|---|---|---|
| `signup-paper-seam.svg` | Create account | Sign-in and sign-up are one email-code screen; there is no separate sign-up form. |
| `brokerage-paper-bank.svg` | Brokerage permissions | No broker connection is available in this build (it needs an approved provider and keys). |
| `fund-overlap-ribbons.svg` | Fund overlap | No look-through holdings data. |
| `earnings-calendar.svg` | Earnings reminder | No event data source. |
| `replay-signpost.svg` | Rule replay | Ask runs a rule forward in Practice; a historical replay screen is not built. |
| `weekly-ledger-book.svg` | Weekly review | The journal covers the account since it started; weekly attribution is not built. |
| `rule-library-oak.svg` | Rule library | One rule at a time; no library screen. |
| `stress-test-leaf.svg` | What-if scenario | No scenario engine. |

When one of these screens is built from real inputs, place its frame as `ASSET_PLACEMENT.csv`
describes and add it to the `ART` table in `apps/mobile/src/ui.tsx`.

## Native builds

The art and the ribbon mark are SVG files, so they are shown on the web build only. Native iOS and
Android builds show the wordmark PNG and draw the ribbon from bands; the artwork is left out
rather than drawn badly. Rendering it natively needs `react-native-svg` or pre-rendered PNGs. The
native builds have not been run in this container (that needs a simulator or a device).

## Layout widths

`useLayout()` in `apps/mobile/src/ui.tsx` picks one of three layouts from the window width:

| Width | Layout | Margins | Content |
|---|---|---|---|
| < 600 px | phone: one column, bottom tab bar | 20 px | up to 560 px |
| 600 – 1,023 px | tablet: one column, wider type, bottom tab bar | 32 px | up to 720 px |
| ≥ 1,024 px | wide: two columns, tabs in the header | 40 px | 1,160 px, centred |

The two-column wrapper keeps the same element tree at every width, so resizing the window does
not reset a screen's state (for example, the outcome of a command pressed in Ask).

The e2e journey captures each view at 390, 768 and 1,440 px (`apps/mobile/e2e-shots/<width>/`).
On a 390 × 844 phone it checks that Today's main action ends above the tab bar.
