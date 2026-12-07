# Foldmark mobile (Expo, P1 Practice client)

The Foldmark Practice client: Expo SDK 58, React Native 0.88, TypeScript. It runs on iOS, Android
and the web (react-native-web).

Every figure it shows comes from the Practice API in `src/axiom/api` (`uv run axiom serve`). No
number from the design mockups is hardcoded. All money is simulated, on the SYNTHETIC fixture
`tests/fixtures/synthetic_market_v1`. The app has no live-trading control, no brokerage login and
no way to move money.

## Run it

From the repository root, the simplest way is one background process. It serves this app, the API
and the background engine together on one local address:

```bash
scripts/foldmark.sh start      # builds dist/ if missing or stale (npm ci on first run)
# open http://127.0.0.1:8787
scripts/foldmark.sh stop
```

The built app calls the origin that served it, so it needs no API address. For live-reload
development, run the API and the Expo dev server separately:

```bash
uv run axiom serve             # terminal 1, repository root: API + background engine on :8787
cd apps/mobile && npm ci && npm run web   # terminal 2: dev server; EXPO_PUBLIC_API_URL is set
```

On a phone running Expo Go, set `EXPO_PUBLIC_API_URL` to an address the phone can reach. `axiom
serve` binds loopback only, so a phone needs a separate, authorised way to reach it; this build
provides none.

Sign-in codes are not emailed. Use **Open demo inbox** on the verification screen. It reads the
service's local demo mailbox, which only exists in `FOLDMARK_ENV=demo`. The sign-in token is held
in memory, so reloading the page signs you out; your Practice account stays.

## Check it

```bash
npm run typecheck                # tsc --noEmit (strict)
../../scripts/e2e_mobile.sh      # from apps/mobile: full journey in headless Chromium (below)
```

`scripts/e2e_mobile.sh` does the following:
1. exports the web build;
2. starts `axiom serve` on a fresh temporary data directory, serving that build and running the
   background engine;
3. drives two journeys with Playwright, `e2e/journey.cjs`. At each named view it captures a
   full-height screenshot at three widths, 390, 768 and 1,440 px, into
   `apps/mobile/e2e-shots/<width>/NN-view.png` (the folder is git-ignored; reduced contact sheets
   are kept in `docs/evidence/g2/`).

Journey A, one account from sign-in to pause:

1. The sign-in page loads the wordmark, the fold artwork and the favicon. It is completed with
   the keyboard alone (Tab to the email field, Tab to **Send sign-in code**, Enter), then a code
   from the demo inbox.
2. Choose the sample portfolio (brokerage is shown as unavailable).
3. Today shows CAD 2,000.00 and a US share of 57.0%, with the river artwork loaded. On a
   390 × 844 phone the main action ends above the tab bar.
4. Ask: why the mix drifted, the $2,000 → $100,000 arithmetic (no leverage), and a rule draft with
   its diff. **Show sources** lists each number's source (`draft:draft-…` for the draft's values).
5. The rule screen: the consent button stays disabled until review-first or automatic is chosen.
6. Check now, review the proposal (sell 7 at about 16.00 USD, with the cost artwork), approve it,
   and advance two sessions.
7. Today shows CAD 1,999.70. The receipt shows sold USD 112.00, converted to CAD 139.70 after a
   CAD 0.30 fee, bought CAD 139.70, and "No real orders sent".
8. Pause. Agent and Today replace their artwork with the plum paused band; new simulated orders
   read "Blocked". Portfolio shows the cash and access artwork and says there is no forecast yet:
   the model needs 21 closes.
9. Today shows the background engine running. Autoplay (every 5 s) moves the market from session 3
   to 4 with no click; then it is stopped.
10. Advance to session 22. Portfolio shows the US fund's 20-session 80% range of −2.9% to +2.9%
    and −0.20% after costs, which says no 20-session outcome has matured yet.

Journey B, a new account through the seven Ask flows, using only the buttons each answer offers:
what changed; cash ideas (one receipt opened and verified); keep this mix (a typed 50%/55% draft
with review-first consent); run in Practice (a dated schedule, **Run in Practice**, then "Practice
run finished" with an activity receipt and "Real orders sent: 0"); why no trade; approve (the live
route is listed as closed; the Practice proposal is approved against its order-sheet digest and
read back from `ledger:practice`); and pause, which returns a receipt, then **Resume**. An
unsupported request ("Show sources") gets the deterministic fallback. Both journeys fail on any
page error or console error, and the run fails if fewer than eight artwork frames were loaded.

Only the web build was exercised here. The iOS and Android builds have not been run: that needs a
simulator or device.

## Screens and where their data comes from

| Screen | API |
|---|---|
| Sign in, verify | `POST /v1/auth/request-code`, `GET /v1/dev/mailbox` (demo), `POST /v1/auth/verify` |
| Choose start | `POST /v1/practice/sample`. Brokerage: not available in this build |
| Today | `GET /v1/portfolio`, `GET /v1/proposals`, `GET /v1/orders`, `POST /v1/practice/advance` (demo market clock), `GET /v1/system/status` (engine line, polled every 3 s), `POST /v1/practice/autoplay` |
| Ask | `POST /v1/ask` (typed flows; drafts only), `GET /v1/ask/tools`; the buttons an answer offers call `POST /v1/practice/run`, `POST /v1/proposals/{id}/approve` (with the order-sheet digest), `POST /v1/account/pause`/`resume` and `GET /v1/receipts/{id}` |
| Rule approval | `POST /v1/rules/consent` with `confirm: true` and an explicit mode |
| Portfolio | `GET /v1/portfolio`, `GET /v1/scan`, `GET /v1/forecasts?horizon=1\|5\|20` (stored E3 records for your session; illustrative model) |
| Agent | `POST /v1/account/pause`/`resume`, `POST /v1/rules/{id}/evaluate`/`revoke`, `GET /v1/orders`, `POST /v1/orders/{id}/cancel`, `GET /v1/journal` |
| Proposal review | `GET /v1/decisions/{id}`, `POST /v1/proposals/{id}/approve` |
| Receipt | `GET /v1/decisions/{id}` (`execution`: orders, fills and FX from ledger events) |

## Known gaps

- **Fonts.** Platform serif and sans stacks stand in for Instrument Serif and Instrument Sans,
  whose rights have not been verified for bundling.
- **Session.** The token is held in memory, so reloading signs you out. Device storage and refresh
  tokens are not implemented.
- **Forecasts.** The ranges come from `fixture-empirical-v1`, an illustrative model on invented
  prices. It is labelled "not validated" on screen and cannot drive an order.
- **Art.** Eight of the sixteen artwork frames from the visual handoff have a matching screen and
  are placed on the web build; the other eight illustrate screens that are not built.
  `design/ASSET_USAGE.md` lists each one. The art is SVG, so native builds leave it out.
- **Not built yet.** Portfolio overlap, stress tests, rule replay, earnings events and weekly
  attribution have no backend inputs yet, so they are not shown.
- **Scaffold.** The project comes from Expo's blank TypeScript template (licence in
  `TEMPLATE_LICENSE`). The icons are rendered from the handoff's brand SVGs in `assets/brand/` (see `design/ASSET_USAGE.md`).
