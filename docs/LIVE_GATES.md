# Live gates: G4 shadow readiness and the G5 go/no-go

Written 2026-12-07. **G4 has not started**: it needs a licensed live feed and a connected
account, and neither exists. **G5 is NO-GO.** Every live capability stays off. No forward shadow
report exists, and none is implied: synthetic rehearsals and drills prove behaviour, not market
results.

## G4 live shadow: readiness

What G4 must show, per the brief, and where each item stands:

| Requirement | State | Evidence in this repository | Blocked on (party / credential) |
|---|---|---|---|
| Licensed live feed | **Missing** | The data plane is ready for it: a point-in-time event store with observation, availability and ingestion times on every event (`src/axiom/dataplane/events.py`), history limited to `available_at ≤ as_of` (`pytest -k point_in_time`), and stale-data blocks per session (`axiom scan`: `STALE_QUOTE`) | **Operator:** a market-data licence (display, storage, use in prompts) and its API key |
| Account-state reconciliation | **Built against the contract double**, not a real account | Drills `timeout_after_accept_reconciles`, `crash_after_send_recovers`, `orphan_fill_locks_submissions`, `restart_reproduces_state`. The data plane's `reconcile` returns every difference between the ledger and the newest broker snapshot visible at a time (G1a) | **SnapTrade:** partner credentials (operator applies). A user's view-only connection with consent |
| No-submit proof | **Ready** | Drill `shadow_sends_nothing`: shadow records a would-send order and the broker sees 0 calls. Drills `observe_places_nothing` and `read_only_adapter_has_no_submit_path`. `axiom.routing.shadow` imports no broker, order or drill module, and `ShadowRunner` has no submit or broker attribute (`tests/unit/test_routing.py`) | none |
| Frozen forecasts | **Ready in SYNTHETIC** | Forecast ids are derived from instrument, as-of time and horizon, and each record and score is stored with its SHA-256. A record is scored only once its maturity session is reached. A rerun adds nothing, and a different payload under an existing id is refused (`src/axiom/execution/forecast.py`, `axiom forecast`, E3). EXP-0004's prospective protocol writes action values append-only and hashed before each outcome window opens | Real inputs (the licensed feed) |
| Monitored costs | **Cloud designed** | `axiom infra cost` and the budget alarms (`docs/CLOUD.md` sections 5–6). Data and broker fees are unknown until contracts exist | **Operator:** provider price sheets |
| A place to run it | **Designed, not applied** | `docs/CLOUD.md`; `docs/RUNBOOK_CUTOVER.md`. The shadow runner and the live layers sit in `axiom.routing`, which is not yet wired to the hosted API (`docs/BROKER_CONTRACT.md`, "Not yet done") | **Operator:** AWS accounts and approval. **Engineering:** wire `LIVE_OBSERVE` and `LIVE_SHADOW` into the hosted runtime, and deliver R-ENG-1 and R-ENG-2 (shared store, separate worker) so the shadow survives deployments |

### The forward shadow report G4 requires

This is the content, so the first report can be checked against it. Nothing below is filled in.

- **Period.** At least what EXP-0004 preregisters for the prospective phase: 6 months and 200
  decisions before any evaluation. A first operational report can come earlier and must say it
  is operational only.
- **Latency.** Data age at each decision (median, 95th percentile, maximum). Decision compute
  time. Schedule adherence: sessions run on time, late or missed.
- **Coverage.** Per session: instruments requested, unknown, available, eligible, fresh, stale
  and shortlisted. This is the same breakdown `axiom scan` prints today.
- **Outages.** Provider gaps and their durations. Stale-data blocks. Incident shutdowns. Restarts,
  and whether each reconciled cleanly.
- **Performance.** Each intended order is measured against the next feasible fill at observed
  prices after spread, fees and FX, and against hold and the preregistered baselines, with
  uncertainty. Frozen forecasts are scored at maturity.
- **Operational readiness.** Alarms that fired and their acknowledgement times. Reconciliation
  breaks. Broker status changes the shadow could not explain. The cost of the period against
  the budget.

## G5 approved limited live: written go/no-go

**Decision: NO-GO.** Every condition below is false or unverified. Under the brief, a false or
missing gate keeps live trading off. The five dispatch layers in `docs/BROKER_CONTRACT.md` stay at
their defaults:

1. Deployment capability: `FOLDMARK_LIVE_ORDER_CAPABILITY` is set by no file in this repository,
   and a test checks that.
2. Operator authorization: none is signed, and no operator key is pinned (the risk service's
   pinned keys default to none; only the drills supply a test key).
3. Tenant mode: no tenant is in `LIVE_APPROVE`, and `RiskService.check_mode_change` is the only
   way there.
4. Trade-scoped connection: none exists. The routing layer's only adapters are `ContractBroker`
   (the simulated `foldmark-paper` contract double) and `ReadOnlyBrokerAdapter`, which has no
   submit or cancel path. The provider rows in the capability matrix are read-only, and none is
   integrated.
5. Per-order approval: built in the routing layer, bound to the order sheet digest with a fresh
   step-up, and unreachable while layers 1–4 are closed.

Drill `live_gates_each_veto` shows that removing any single one of 15 conditions vetoes with 0
broker calls. Drill `live_off_by_default` shows a fully approved order is vetoed when only the
deployment capability is at its default.

**What a user sees.** Portfolio shows "Live trading: Off" with "This build has no live order
route" (`apps/mobile/src/screens/Portfolio.tsx`). Asking about live trading lists the same five
gates, each with its state and the reason it is closed (`live_gates()` in
`src/axiom/api/ask.py`). Nothing in chat can open one.

Even after a go, the risk service allows only the `manual:user-entered-v1` model in
`LIVE_APPROVE`. The first live workflow is manual order entry with per-order approval. No model
is promoted for live use.

| Condition | State | Owner (role) | Named owner |
|---|---|---|---|
| G4 passed: a forward shadow report meeting the bar above | Not started | Operator; Engineering | Unassigned |
| Securities assessment: registration or registered-partner model, personalized advice and discretion (CSA Staff Notice 31-342), AI systems (CSA Staff Notice and Consultation 11-348), recordkeeping. Both notices are summarized in `docs/REFERENCES_VERIFIED.md`; their current status was not re-confirmed | Not started | Qualified Canadian securities counsel, engaged by the operator | Unassigned |
| Privacy assessment: consent, cross-border processing, retention and deletion (federal and provincial law) | Not started | Qualified Canadian privacy counsel | Unassigned |
| Provider approvals: SnapTrade production access, and the brokerage's trade scope and client-order-id semantics confirmed for each integration | Not started | Operator, with SnapTrade and each brokerage | Unassigned |
| Market-data licence that covers live display and decisions | Not started | Operator, with the data provider | Unassigned |
| Agreed risk: per-order cap, daily loss and pause thresholds, permitted instruments, written into the signed operator authorization | Not started | Operator (risk owner), with counsel | Unassigned |
| Customer consent and per-order authorization: consent text reviewed by counsel; per-order approval bound to the order sheet digest with a fresh step-up | Built and drilled in the routing layer, not in the app; text and review missing | Operator; counsel; Engineering | Unassigned |
| Live path in the hosted API: the routing layer wired in, its submit boundary a per-tenant PostgreSQL advisory lock, and its circuit breaker and controls moved to the transactional database (`docs/BROKER_CONTRACT.md`, "Not yet done") | Not built | Engineering | Unassigned |
| Staffed incidents: an on-call rotation, a paging path, and an incident drill on the hosted system (incident shutdown is built: `axiom ops incident`) | Not started | Operator | Unassigned |
| Hosted production with R-ENG-1 to R-ENG-3, passkeys or MFA (`docs/SECURITY.md`), and a restore drill | Not started | Engineering; Operator (accounts) | Unassigned |
| Independent security review of the live path | Not started | An independent reviewer chosen by the operator | Unassigned |

An unassigned owner is itself a missing gate. A go needs every row to have a named person and a
dated record. The operator then decides, and the decision is recorded here with its date and
signature.
