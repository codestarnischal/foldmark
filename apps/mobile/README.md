# Foldmark mobile (Expo, P1 Practice client)

The Foldmark Practice client: Expo SDK 58, React Native 0.88, TypeScript. It runs on iOS, Android
and the web (react-native-web).

Every figure it shows comes from the Practice API in `src/axiom/api` (`uv run axiom serve`). No
number from the design mockups is hardcoded. All money is simulated, on the SYNTHETIC fixture
`tests/fixtures/synthetic_market_v1`. The app has no live-trading control, no brokerage login and
no way to move money.

## Run it

```bash
# terminal 1, repository root: the API on 127.0.0.1:8787 (demo environment, local demo mailbox)
uv run axiom serve

# terminal 2
cd apps/mobile
npm ci
npm run web             # Expo dev server; open the printed URL
# or a static build:
EXPO_OFFLINE=1 npx expo export --platform web --output-dir dist
python3 -m http.server 8081 --bind 127.0.0.1 --directory dist
```

The client calls `EXPO_PUBLIC_API_URL`, which defaults to `http://127.0.0.1:8787`. On a phone
running Expo Go, set it to an address the phone can reach. `axiom serve` binds loopback only, so
a phone needs a separate, authorised way to reach it; this build provides none.

Sign-in codes are not emailed. Use **Open demo inbox** on the verification screen. It reads the
service's local demo mailbox, which only exists in `FOLDMARK_ENV=demo`.

## Check it

```bash
npm run typecheck                # tsc --noEmit (strict)
../../scripts/e2e_mobile.sh      # from apps/mobile: full journey in headless Chromium (below)
```

`scripts/e2e_mobile.sh` does the following:
1. starts the API on a fresh temporary data directory;
2. exports and serves the web build;
3. drives one journey with Playwright, `e2e/journey.cjs`, saving a screenshot at each step to
   `apps/mobile/e2e-shots/`.

The journey:

1. Sign in with an email code from the demo inbox.
2. Choose the sample portfolio (brokerage is shown as unavailable).
3. Today shows CAD 2,000.00 and a US share of 57.0%.
4. Ask: why the mix drifted, the $2,000 → $100,000 arithmetic (no leverage), and a rule draft with
   its diff.
5. The rule screen: the consent button stays disabled until review-first or automatic is chosen.
6. Check now, review the proposal (sell 7 at about 16.00 USD), approve it, and advance two sessions.
7. Today shows CAD 1,999.70. The receipt shows sold USD 112.00, converted to CAD 139.70 after a
   CAD 0.30 fee, bought CAD 139.70, and "No real orders sent".
8. Pause, then check that the forecast range reads "unavailable".

Only the web build was exercised here. The iOS and Android builds have not been run: that needs a
simulator or device.

## Screens and where their data comes from

| Screen | API |
|---|---|
| Sign in, verify | `POST /v1/auth/request-code`, `GET /v1/dev/mailbox` (demo), `POST /v1/auth/verify` |
| Choose start | `POST /v1/practice/sample`. Brokerage: not available in this build |
| Today | `GET /v1/portfolio`, `GET /v1/proposals`, `GET /v1/orders`, `POST /v1/practice/advance` (demo market clock) |
| Ask | `POST /v1/ask` (deterministic parser; drafts only) |
| Rule approval | `POST /v1/rules/consent` with `confirm: true` and an explicit mode |
| Portfolio | `GET /v1/portfolio`, `GET /v1/scan` (forecast range: unavailable) |
| Agent | `POST /v1/account/pause`/`resume`, `POST /v1/rules/{id}/evaluate`/`revoke`, `GET /v1/orders`, `POST /v1/orders/{id}/cancel`, `GET /v1/journal` |
| Proposal review | `GET /v1/decisions/{id}`, `POST /v1/proposals/{id}/approve` |
| Receipt | `GET /v1/decisions/{id}` (`execution`: orders, fills and FX from ledger events) |

## Known gaps

- **Fonts.** Platform serif and sans stacks stand in for Instrument Serif and Instrument Sans,
  whose rights have not been verified for bundling.
- **Session.** The token is held in memory, so reloading signs you out. Device storage and refresh
  tokens are not implemented.
- **Art.** The linocut and folded-paper illustrations are not included in the kit, so they are not
  used.
- **Not built yet.** Portfolio overlap, stress tests, rule replay, earnings events and weekly
  attribution have no backend inputs yet, so they are not shown.
- **Scaffold.** The project comes from Expo's blank TypeScript template (licence in
  `TEMPLATE_LICENSE`). The icons are rendered from `design/brand/foldmark-app-icon.svg`.
