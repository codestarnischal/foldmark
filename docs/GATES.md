# Gate summary (docs/AXIOM_BUILD_SPEC.md §1 and §8)

A gate passes only with an observed result and a reproducible command or review record. Evidence
classes:
- **SYNTHETIC**: the hand-designed fixture `tests/fixtures/synthetic_market_v1`. It validates
  behaviour and accounting, and says nothing about real markets.
- **REAL-HISTORICAL**: downloaded historical data with provenance.
- **PROSPECTIVE**: forward paper results.
- **PRODUCTION**: a deployed service.

Last full run: 2026-12-06, `scripts/verify.sh` exit 0. Environment: Python 3.13.18, uv 0.11.32,
locked `uv.lock`. No network, keys or broker were used.

## Gates

| Gate | Status | Evidence | Remaining dependency |
|---|---|---|---|
| E0 Bootstrap | **met** | `scripts/verify.sh` runs lint, types, 179 tests, fixture verification, backtest, scan, acceptance and replay offline | none |
| E1 Engine slice | **met (SYNTHETIC), after review fixes** | `uv run axiom acceptance`: 47/47 checks against `expected.yaml`. Covers a known candidate, a stale block, a cost-exceeds-edge abstention, a no-trade decision, onboarding $2,000 → $1,999.70, and a restart with 0 appended events. An independent adversarial review found 14 defects (below); all are fixed, each with a regression test in `tests/unit/test_e1_audit_regressions.py` | Real-data version of the same slice needs licensed tradable prices (see E2) |
| E2 Evidence | **partial** | REAL-HISTORICAL: EXP-0001/0002/0003 on French industry portfolios, with manifests, a holdout ledger and reproducibility re-runs (docs/VALIDATION_REPORT.md) | A point-in-time licensed provider for tradable US/CA ETFs and equities. Delay sensitivity is not yet reported. No edge has been established |
| E3 Decision service | not started | Predictive distributions exist (EXP-0003, miscalibrated) | Audited forecast records, allocation, scheduled scans |
| P1 Practice product | **met for the web build (SYNTHETIC)** | `uv run axiom serve` (loopback only) exposes the v1 Practice API. `tests/integration/test_api.py`: 15 tests (review-first journey to $1,999.70, automatic rule on the scheduled job, pause, blocked approval, expiry, restart, cross-user 404s, email-code rules). `scripts/e2e_mobile.sh`: the Expo client's web build, driven in headless Chromium against the running API, completes sign-in → sample → Ask → rule consent → proposal → approval → $1,999.70 receipt → pause, with 15 on-screen checks and 0 page errors | iOS and Android builds are not exercised (need a simulator or device). Fonts are platform stand-ins (licence unverified). No optional mock broker |
| P2 Pilot readiness | not started | n/a | Prospective paper evaluation, staging, backups |
| P3 Read-only public product | not authorised | n/a | Operator approval, legal review, provider production access |
| Live assessment | not authorised | n/a | Separate operator and user authorisation. **No live submission route exists in this build** |

## Capabilities (one row each)

| Capability | Command | Observed result (2026-12-06) | Evidence | Remaining dependency |
|---|---|---|---|---|
| Fixture integrity | `uv run axiom fixture verify` | sha256 of 6 files match `MANIFEST.json`; regeneration is byte-identical | SYNTHETIC | none |
| Fixture regeneration | `uv run axiom fixture regenerate --out DIR` | Writes 4 data files identical to the committed ones; refuses an existing path | SYNTHETIC | none |
| Typed money and units | `uv run pytest tests/unit/test_money.py` | Floats refused; whole cents enforced; mixed-currency sums raise; adverse tick rounding; LIVE mode unrepresentable | SYNTHETIC | none |
| Point-in-time market stream | `pytest -k point_in_time` | For every session and instrument, history at the decision time contains only bars with `available_at ≤ as_of` | SYNTHETIC | Real provider timestamps |
| Universe scan with distinct counts | `uv run axiom scan --session 40` | requested 8, unknown 1, available 6, eligible 6, fresh 5, stale 1, shortlisted 1 | SYNTHETIC | Real universe and provider rate limits |
| Forecast and edge after costs | same | alpha gross 1.9048%, cost 0.28%, net 1.6248% (CANDIDATE); gamma 0.1333% − 0.28% (COST_EXCEEDS_EDGE) | SYNTHETIC, illustrative model `fixture-momentum-v1` | A validated model. No model passes its preregistered criteria; the model allowlist blocks this one on REAL data |
| Reference-portfolio backtest | `uv run axiom backtest` | cash 1.0000; buy-and-hold 50/50 0.9990 (= 1/1.001); equal weight 1.0588; momentum 1.0264 (= 12.74/12.40/1.001). Next-session execution, risk-checked | SYNTHETIC | Real tradable data |
| Policy gate (proposal and execution) | `pytest tests/unit/test_e1_engine.py` | Vetoes: STALE_QUOTE, ACCOUNT_VERSION_CHANGED, PROPOSAL_EXPIRED, INSUFFICIENT_SETTLED_CASH (unsettled proceeds not spendable), PAUSED, CONSENT_REQUIRED after a consent change or revoke, REGISTRY_MODEL_UNAVAILABLE on REAL data | SYNTHETIC | Drawdown-trigger pause and liquidity limits are not implemented yet |
| Paper simulator | same | Fill at the first event after the decision (s41, never s40); partial fills 10/10/5 at a 10% participation cap; a cancel takes effect at its request time, so fills observed before it stand and later ones never happen; zero capacity recorded as NO_FILL; a missing next bar expires the order and releases its reserve; the execution recheck uses the fill's real value and clips buys to the consented `max_order_value` | SYNTHETIC | Fill realism versus real quotes (spread/volume data) |
| Multi-currency plan | `uv run axiom acceptance` | Sell 7 US @ 16.00 → USD 112.00 unsettled → settles at the s3 open → FX 140.00 − 0.30 → buy 5.588 CA @ 25.00. Total 1999.70; US weight 0.500075. FX events state `rate_quote: CAD_PER_USD` and a CAD fee; the fold rejects any conversion that does not equal USD→CAD `cents(usd × rate) − fee` or CAD→USD `cents((cad − fee) / rate)`. A plan whose buy instrument has no quote FAILS with DATA_UNAVAILABLE and keeps the cash | SYNTHETIC | Broker-specific settlement and FX rules |
| Pause during execution | `pytest -k pause` | An unfilled open order is REJECTED (PAUSED); a partly filled order keeps its fills and its remainder is CANCELED; new submissions blocked; plan waits (PAUSED_WAITING) and completes after resume | SYNTHETIC | Owner-visible pause in the app (P1) |
| Ledger integrity and restart | `uv run axiom replay --db FILE` | Hash chain (now covering idempotency key and command grouping) verified; every account replays to its stored snapshot; tampered event or snapshot gives ReconciliationError (exit 3); restart mid-plan equals an uninterrupted run; re-running appends 0 events; a second writer with a stale view is refused (ConcurrencyError); order and decision ids are deterministic, so two clean runs give identical state hashes. Not detected: deleting the newest events and rewriting the snapshot to match (no external anchor or signature yet) | SYNTHETIC | PostgreSQL and concurrency for a hosted pilot; an external checkpoint to detect tail truncation |
| Idempotency and tenant isolation | `pytest -k "idempot or tenant"` | Retries have no duplicate effect; keys are scoped per tenant; a key reused by another account or for a different request raises IdempotencyConflict; another tenant cannot load an account | SYNTHETIC | none for the demo (API ownership checks: see Practice API row) |
| Decision explanation | `uv run axiom acceptance --explain`; `uv run axiom explain --db FILE --decision ID` | The no-trade decision is explained from its stored record: per-instrument status and reason codes | SYNTHETIC | Plain-language chat rendering (P1) |
| Practice API: auth | `pytest tests/integration/test_api.py -k "codes or sends or identical or production"` | Email codes: HMAC verifier stored (never the code), single use, 10-minute expiry, lock after 5 wrong attempts, 5 sends per hour (429), identical responses for known and unknown emails; session tokens stored as SHA-256 digests; the local mailbox route exists only in `environment=demo`, and any other environment is refused at start-up | SYNTHETIC (local demo mailbox) | Real email delivery, refresh tokens and hosted secrets (P2) |
| Practice API: first-run journey | `pytest tests/integration/test_api.py` | Sign in → sample CAD 2,000 (US 57%) → "Why did my mix drift?" → draft rule with diff (no ledger change) → confirm → proposal → approve → advance 2 sessions → $1,999.70, fee CAD 0.30, journal change −0.30. Unconfirmed consent/approval return CONFIRMATION_REQUIRED; a proposal approved after a pause is BLOCKED (PAUSED, ACCOUNT_VERSION_CHANGED); an unapproved proposal EXPIRES at the next close; other users get 404; restart keeps the account | SYNTHETIC | Mobile client (P1) |
| Practice API: chat | same | Deterministic parser: goal arithmetic ($2,000 → $100,000 = 50.00×, 4,900.0% before costs, explicitly no leverage), drift explanation, rule drafts, pause help, scan, portfolio; anything else is UNSUPPORTED with the supported list. No LLM is called | SYNTHETIC | Opt-in LLM adapter only after redaction and schema validation |
| Mobile client (Expo) | `cd apps/mobile && npm run typecheck`; `scripts/e2e_mobile.sh` | Strict TypeScript passes. The web build renders Today, Ask, Portfolio and Agent plus rule approval, proposal review and receipt from API data only. It shows the forecast range as "unavailable", the brokerage as "not available in this build", and "No real orders sent" on the receipt. The consent button stays disabled until a mode is chosen; controls expose ARIA roles, labels and disabled/selected/checked state | SYNTHETIC; web only | Native builds; Dynamic Type and screen-reader passes on devices; licensed fonts |
| Local service | `uv run axiom serve` | Serves on 127.0.0.1:8787; `/v1/health` reports `live_trading: false`; refuses a non-loopback `--host` (exit 2) | SYNTHETIC | Hosted deployment needs operator authorisation |
| Real-data research pipeline | `uv run axiom ingest`, `axiom run EXP-…` | See docs/VALIDATION_REPORT.md (M0–M2) | REAL-HISTORICAL | Data is academic industry portfolios: not tradable |
| Hybrid TLS / ML-DSA receipt demo (`reference/security/Foldmark_PQ_TLS_PoC.py`) | `python3 -I reference/security/Foldmark_PQ_TLS_PoC.py` | Inspected first: it only runs the local `openssl` binary on 127.0.0.1, with temporary files that are removed on exit. Run once; it **failed closed** with "The temporary TLS server did not start" because this container has OpenSSL 3.0.13, which has neither X25519MLKEM768 nor ML-DSA-65. Its "RFC 10024" citation is unverified here | none: the demo did not run | OpenSSL ≥ 3.5 (an environment change). This demo covers one loopback link with a classical ECDSA certificate; it says nothing about broker or partner links |

## Independent review

**Scope.** A subagent that had not written the code reviewed `src/axiom/execution/`, with
instructions to break it. It wrote one reproduction script per finding against the fixture. I
fixed each finding and turned each script into a regression test in
`tests/unit/test_e1_audit_regressions.py`, named after the finding. The E1 status above was
"met" before this review and is "met" again only because of these fixes.

| Id | Finding (reproduced before the fix) | Fix |
|---|---|---|
| C1 | Reading a missing cash bucket (`bucket("USD")`) inserted an empty bucket into the cached state. The next snapshot hash then disagreed with replay, and restart failed closed | `bucket()` returns a copy and never inserts; mutations go through `_wallet()` |
| C2 | CAD→USD plan conversions multiplied by USDCAD (CAD per USD). CAD 1,000 became about USD 1,250. The fold's identity check used the same formula, so the ledger accepted money creation | One `fx_leg()` for both directions (divide for CAD→USD); FX events must state `rate_quote: CAD_PER_USD` and a CAD fee; the fold recomputes and rejects anything else |
| C3 | When an order had nothing left to fill, the engine wrote ORDER_REJECTED and then NO_FILL under the same idempotency key. The second write was treated as a replay that reset the cache, so `advance` looped forever. A replay also returned the caller's stale state | Missing `return` added; NO_FILL only for zero capacity; a replayed key now returns the state loaded from the ledger |
| M1 | A pause, consent change or expiry while an order was PARTIAL emitted ORDER_REJECTED, an illegal transition, so every later `advance` failed | An execution-stage veto cancels the remainder (PARTIAL → CANCELED with reasons); fills stand |
| M2 | A command committed after a due settlement or fill made `advance` try to back-date that item forever | Every command first processes events already due ("catch-up") |
| M3 | A cancel was scheduled at the order's submission time, so cancelling after a fill event erased that fill with hindsight | Cancels take effect at their request time |
| M4 | Two engines on one ledger file both committed against their own cached state; the file then failed to replay | Version check inside the write transaction (ConcurrencyError); the refused writer drops its cache |
| M5 | An account id opened in DEMO could be opened again in PRACTICE, making it unloadable | Refused unless the mode matches (then it is an idempotent retry) |
| m1 | An `open_account` retry replaced the cached account with a blank one | Returns the live state |
| m2 | An idempotency key reused by another account returned that account's order as a success | IdempotencyConflict for another account or a different request |
| m3 | The execution recheck passed zeros for equity and order value, so a fill above `max_order_value` was accepted | Real values at the fill; buys clipped to the limit; a buy whose weight limit cannot be valued is vetoed (DATA_UNAVAILABLE) |
| m4 | The plan's FX step converted gross sale proceeds although only value − commission was credited | Converts net proceeds. A notional buy's budget and completion now count commissions |
| m5 | A plan whose buy instrument had no quote waited forever with no reason recorded | Plan FAILS with DATA_UNAVAILABLE; cash stays |
| m6 | A retried `create_plan` after a veto appended a second failure step (no idempotency key) | Deterministic key |
| notes | Idempotency key and command grouping were outside the hash; ids came from `uuid4`; FX age used the UTC date; the fixture calendar lacked Good Friday | Hashed (schema v2); deterministic `ord-`/`dec-` ids; FX age by Toronto session; 2026-04-03 added as a holiday (only sessions 63–64 moved; no expected value changed) |

**Not fixed (documented limitation).** Someone with write access to the file can delete the newest
events and rewrite the snapshot to match, and the chain will still verify. Detecting that needs
an anchor outside the file, such as a signed checkpoint (see the security row).
