# Real data, broker and service capability matrix

Every capability falls into one of four separate states. A capability counts as being in a state
only when it is listed in that state's column:

- **Offline:** tested in this repository with fixtures, recorded files or contract doubles.
- **Real feed or service:** exercised against the real provider.
- **Paper or sandbox broker:** verified against a third party's paper or sandbox account.
- **Production:** authorized for real users or real money.

No capability is authorized for production. No third-party paper or sandbox broker has been used.
State as of 2026-12-07, commit on `claude/foldmark-live-build`.

## Market and reference data

| Capability | Offline | Real feed or service | Paper or sandbox broker | Production | Blocked on (party / credential) |
|---|---|---|---|---|---|
| Synthetic market (`tests/fixtures/synthetic_market_v1`) | **Yes.** `axiom acceptance` 47/47, `axiom scan`, `axiom backtest`, `axiom forecast`; hashes checked by `axiom fixture verify` | n/a (SYNTHETIC by design) | n/a | Demo only (Render, labelled SYNTHETIC) | none |
| Kenneth R. French Data Library (industry and factor returns) | Yes (hashed raw snapshots replay) | **Yes, historical.** Downloaded by `axiom ingest` for EXP-0001..0003 (REAL-HISTORICAL; `docs/VALIDATION_REPORT.md`) | n/a | No. Research only: not tradable, no explicit licence terms | none for research; not usable for trading decisions |
| FRED DEXCAUS (CAD per USD) | Yes | **Yes, historical** (reporting only; published with a lag) | n/a | No | none for research |
| Bank of Canada Valet FX (FXUSDCAD) | **Yes.** The recorded 2026-12-04 snapshot (2,475 fixings) replays through the data plane (`axiom dataplane`) | Historical, from that recorded snapshot. Live requests are blocked from this build container | n/a | No | Network access from the deployment, plus attribution (Bank of Canada terms) |
| Licensed US and Canadian equity and ETF prices (daily or intraday, point in time) | The adapter contract and data plane are tested with fixtures | **No.** No provider is contracted | n/a | No | **Operator:** choose a provider, sign a licence that covers display, storage and use in prompts, and supply the API key |
| Quotes and spreads for EXP-0004 (execution-aware decisions) | Synthetic known answers (`axiom research eap-synthetic`) | **No** | n/a | No | **Operator:** the same licensed provider, with quote history |

## Accounts and brokers

| Capability | Offline | Real feed or service | Paper or sandbox broker | Production | Blocked on (party / credential) |
|---|---|---|---|---|---|
| Practice paper simulator (E1 engine; the hosted Practice flow) | **Yes.** Acceptance 47/47; replay and restart; `tests/integration/test_api.py` | n/a (simulated by design) | It *is* a simulator in this repository, not a third party's paper account | Demo only (Render) | none |
| Order routing and the broker adapter contract (`foldmark-paper` contract double) | **Yes.** `axiom routing drill` 29/29: idempotency, timeouts, reconciliation of unknown status, cancel/fill race, late fill, circuit breaker, pause at the submit boundary, kill switch, five live gates | No | **No.** No sandbox account exists | No. Live dispatch is off by default behind five layers (`docs/BROKER_CONTRACT.md`) | See the next rows |
| SnapTrade → Questrade (read; trading not confirmed) | Contract only | **No.** Not connected | No | No | **SnapTrade:** partner client ID and consumer key (operator applies). **Questrade:** access approval where the provider requires it. Privacy and securities review |
| SnapTrade → Interactive Brokers (read-only per provider docs) | Contract only | No | No | No | Same as above |
| SnapTrade → Wealthsimple (read; trading not confirmed) | Contract only | No | No | No | Same as above. Credentials are entered only in SnapTrade's portal, never in Foldmark |
| Live order submission (`LIVE_APPROVE`) | Gate tests only (`live_gates_each_veto`, `live_off_by_default`) | No | No | **No (G5 no-go)** | All of `docs/LIVE_GATES.md`, G5 |

## Services around the product

| Capability | Offline | Real feed or service | Paper or sandbox broker | Production | Blocked on (party / credential) |
|---|---|---|---|---|---|
| Ask Foldmark, deterministic flows | **Yes.** `tests/integration/test_ask_flows.py`; e2e journey B (seven flows) | n/a | n/a | Demo only | none |
| Optional language-model provider (open-ended text) | Scripted fakes and a mock HTTP transport; request shape checked | **No.** No provider call was made | n/a | No (off by default) | **Operator:** decide to use a provider and supply a key (billed). Privacy review of what may be sent |
| E-mail delivery of sign-in codes | Demo mailbox only (refused outside `environment=demo`) | No | n/a | No | **Operator:** a sending domain (for example Amazon SES production access). Engineering: R-ENG-3 |
| Hybrid post-quantum TLS | **Yes, on loopback.** 13 transport scenarios, 56/56 acceptance rows | Not measured. This container cannot reach real endpoints directly | n/a | n/a | **Operator:** run `axiom security probe` against each real hop after deployment |
| ML-DSA-65 receipts, checkpoints and backup manifests | **Yes** (local signer; tamper tests) | KMS-backed signing not exercised | n/a | No | **Operator:** an AWS account and an approved test context for KMS `ML_DSA_65` |
| AWS `ca-central-1` hosting | **Statically checked.** `axiom infra check` 34/34; cost estimate | **Not applied.** No plan or apply against AWS | n/a | No | **CI or operator:** run Terraform (`infra/scripts/lint.sh`). **Operator:** two AWS accounts, a domain and approval for billed resources (`docs/CLOUD.md` C1–C4) |
| Render public demo | n/a | **Live** (demo): https://foldmark-demo.onrender.com, built from `main` at `b474cd1` | n/a | Demo only: SYNTHETIC, simulated money, no broker | Moving the newer work there needs a merge to `main` (resets demo data): operator decision |
