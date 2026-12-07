# Broker adapter contract, order routing and the live gates

Status at 2026-12-07: implemented and tested **offline against a contract double**. No adapter in
this repository can send an order to a real broker, and no broker has been connected. Code:
`src/axiom/routing/`. Evidence: `uv run axiom routing drill` (29 scenarios) and
`tests/unit/test_routing.py`.

## Tenant modes

| Mode | Reads | Orders | Data it may act on | How a tenant gets there |
|---|---|---|---|---|
| `PRACTICE` (default) | sample or simulated account | paper only, to a simulated broker | SYNTHETIC or real | default; moving down to it is always allowed |
| `LIVE_OBSERVE` | real account and market data via a read connection | none of any kind | real only | verified read connection (risk-checked transition) |
| `LIVE_SHADOW` | as above | intended orders recorded by `ShadowRunner`; never dispatched | real only | verified read connection |
| `LIVE_APPROVE` | as above | real orders, one user approval each | real only | verified read connection, deployment capability, operator authorization, trade-scoped connection |

Each mode keeps its order book in its own directory (`mode_root(data_dir, mode)`), and an order
book file records its mode and refuses another mode's sheets. The client order id is derived from
the sheet digest, which includes the mode, so Practice and live ids cannot collide.

## Live dispatch: five independent layers, all off by default

1. **Deployment capability.** `FOLDMARK_LIVE_ORDER_CAPABILITY=enabled` (exact value; anything else,
   including absent, is off). No file in this repository sets it; a test checks.
2. **Operator authorization.** An ML-DSA-65 signed document naming tenant, account, broker,
   environment, a per-order cap in base currency, and a validity window, verified against an
   operator public key pinned in deployment configuration. A forged, expired, out-of-scope or
   unpinned authorization vetoes.
3. **Tenant mode** `LIVE_APPROVE`, reached only through `RiskService.check_mode_change`.
4. **Trade-scoped connection.** Scope comes from the adapter class (the provider's granted scope),
   never from configuration. `ReadOnlyBrokerAdapter` has no submit or cancel path at all.
5. **Per-order approval** in the app, bound to the order sheet digest, with a fresh step-up
   (passkey or e-mail code) no more than 5 minutes before it. Any change to the order changes the
   digest and the old approval authorizes nothing.

Drill `live_gates_each_veto` shows all five satisfied sends one order to the contract double, and
each of 15 single removals vetoes with 0 broker calls. Drill `live_off_by_default` shows a fully
approved live order is vetoed when only the deployment capability is at its default. Separately,
the risk service only allows the `manual:user-entered-v1` model in `LIVE_APPROVE`: no model is
promoted for live trading.

## The risk service

`RiskService.check(sheet, facts, stage, now)` is deterministic, independent of the proposal and
chat code (a test checks its imports), and records every evaluation in an append-only journal
before the caller can act. It returns **every** reason that applies. It runs at creation and again
immediately before dispatch with fresh facts. Checks: mode and stage; tenant/account ownership;
risk-policy version; model allowlist per mode and data origin; proposal expiry; account snapshot
version; price presence, age and origin (real-only in live modes); price move and limit-price band
against the proposal's reference; FX presence and age; cash net of open-order reserves; holdings
net of open sells (no shorting); order notional; position weight; non-base currency exposure;
daily turnover; order rate; participation in average daily volume; estimated cost; pause; kill
switch; circuit breaker; standing consent or per-order approval; step-up; broker capability;
paper/simulated broker rules; deployment capability; operator authorization.

## Adapter contract (what a real adapter must provide)

| Operation | Required behaviour | How the router relies on it |
|---|---|---|
| `submit(SubmitRequest)` | De-duplicate on our client order id: a resend returns the existing order | A resend after an unresolved outcome can never create a second order |
| | Raise `BrokerTimeout` when the outcome is unknown; `BrokerUnavailable` only when the request provably never left; `BrokerRejected` for a business refusal | UNKNOWN is reconciled before any resend; NOT_SENT is retried with backoff; REJECTED is final |
| `lookup(client_order_id)` | Return status, cumulative fill and executions, or `None` if the broker has no such order | Reconciliation after timeouts, crashes and restarts |
| `cancel(client_order_id)` | Return `CANCELED`, or `CANCEL_REJECTED` when the order already finished | Cancel/fill races resolve to the broker's answer |
| Execution reports | Unique `exec_id` per execution, the same across webhook and polling | Each execution is applied once |
| `capabilities` | Scope, order types, time in force, fractional, asset classes, currencies, id de-duplication and lookup, rate limit, production approval | Anything not listed vetoes (fail closed) |

## Failure handling (each row is a drill scenario)

| Situation | Behaviour |
|---|---|
| Create retried | Same sheet, same id, one order (`idempotent_create`) |
| Timeout after the broker accepted | UNKNOWN; not resent; lookup finds it; OPEN (`timeout_after_accept_reconciles`) |
| Timeout before the broker saw it | UNKNOWN; two not-found lookups 30 s apart; one resend with the same id (`timeout_before_accept_resends_same_id`) |
| Lookup is eventually consistent | The resend hits broker de-duplication: one order (`stale_lookup_cannot_duplicate`) |
| Process dies after the send | SUBMITTING was committed first; restart marks it UNKNOWN and reconciles (`crash_after_send_recovers`) |
| Duplicate webhook or webhook + poll | Applied once (`duplicate_webhook_applied_once`) |
| Fill beats a cancel | CANCEL_REJECTED then FILLED (`cancel_fill_race`) |
| Fill after a cancel | Applied, flagged late; reserve released (`late_fill_after_cancel`) |
| Repeated transport failures | Breaker opens after 3, half-opens after 5 min, closes on success (`circuit_breaker_opens_and_recovers`) |
| Fill for an order we never created | Recorded as an orphan; submissions locked until an operator reset (`orphan_fill_locks_submissions`) |
| Overfill | Recorded, flagged, submissions locked (`overfill_is_an_anomaly`) |
| Pause after the risk re-check | Blocked at the submit boundary (`pause_at_the_submit_boundary`) |
| Pause during a send | Waits for the in-flight send, lists it as open; nothing later is sent (`pause_waits_for_in_flight_submit`) |
| Pause with a queue | Queued orders withheld, open orders listed; resume revives nothing (`pause_withholds_queue`) |
| Kill switch | Vetoes every dispatch (`kill_switch_blocks_all`) |
| Data goes stale before dispatch | DATA_STALE (`stale_data_vetoed_at_dispatch`) |
| Cash already reserved | INSUFFICIENT_CASH (`reserves_count_against_cash`) |
| Account changed after the proposal | SNAPSHOT_CHANGED (`snapshot_change_requires_new_proposal`) |
| Ledger edited | Triggers refuse UPDATE/DELETE; hash chain detects an edit made around them (`ledger_tamper_detected`) |
| Restart | Same orders, cash and holdings; nothing resent (`restart_reproduces_state`) |

## Capability matrix (`uv run axiom routing capabilities`)

| Integration | Scope | Orders | Client-id de-dup + lookup | Simulated | Production approved | Source |
|---|---|---|---|---|---|---|
| `foldmark-paper` (contract double) | TRADE | MARKET, LIMIT; DAY, GTC, IOC | yes | yes | n/a | this repository |
| SnapTrade → Questrade | READ | none recorded | not verified | no | no | SnapTrade docs: OAuth connection; trading access level not confirmed |
| SnapTrade → Interactive Brokers | READ | none | not verified | no | no | SnapTrade docs: read-only |
| SnapTrade → Wealthsimple | READ | none recorded | not verified | no | no | SnapTrade docs: credentials entered in SnapTrade's portal, never in Foldmark |

"Not verified" means not confirmed from provider documentation during this build (see
`docs/REFERENCES_VERIFIED.md`); none of these integrations is implemented. Connecting any of them
needs SnapTrade partner credentials (operator), the provider's production approval where it
applies, and a privacy and securities review. Trading additionally needs the provider's
confirmation of trade scope and client-order-id semantics, a sandbox test against this contract,
and the separate G5 authorization.

## Not yet done

- The hosted Practice flow (`axiom.api`) still runs on the E1 engine's paper simulator; the routing
  layer is exercised by its drill and tests and is not yet wired to the API.
- Multi-process deployment needs the submit boundary as a shared lock (a PostgreSQL advisory lock
  per tenant) instead of the in-process lock used here.
- The circuit breaker and controls live in SQLite next to each order book; the hosted pilot moves
  them to the transactional database with the same append-only rules.
