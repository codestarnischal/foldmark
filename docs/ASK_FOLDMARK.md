# Ask Foldmark: structured flows, grounding and the optional language model

Ask answers questions about a Practice account from the engine's own records. Every number in an
answer carries its source and the record behind it. Nothing Ask says changes the account. Changes
happen only through separate commands that the user starts with an explicit control, and the
server checks each one again.

Code: `src/axiom/api/ask.py` (flows and tool allowlist), `grounding.py` (claims),
`chat.py` (deterministic parser), `llm.py` (optional provider boundary), `service.py` (the
confirmed commands). Tests: `tests/integration/test_ask_flows.py`,
`tests/unit/test_ask_grounding.py`.

Evidence class for everything here: **SYNTHETIC** market data (`synthetic_market_v1`) and
**SIMULATED** Practice fills. No answer is market evidence or advice.

## The seven flows

| Ask | Flow | Tools called | The answer carries | Control offered (user action) |
|---|---|---|---|---|
| "What changed today?" | `WHAT_CHANGED` | `account.portfolio`, `account.valuation_at`, `market.closes`, `ledger.window` | Change since the previous session, split into price effect per holding, USD/CAD effect, and simulated trades and costs; exposure by holding, currency and cash; price date and age; the fixture source | none |
| "What would you do with the cash?" | `CASH_IDEAS` | `account.portfolio`, `rules.constraints`, `scan.candidates`, `forecast.records`, `costs.estimate`, `receipt.record` | Settled, reserved and unsettled cash in CAD; a ranked list with hold as an explicit option; for each candidate the after-cost expected return, the round-trip cost, and the forecast's 10th–90th percentile range with its record id; one immutable receipt per option plus a decision receipt | Open the decision receipt |
| "Keep my portfolio close to this mix" | `KEEP_MIX` | `account.portfolio` (for "this mix"), `draft.mix_rule` | A typed draft: target, trigger (one-sided, above the upper band), scope, mode, limits, expiry; the exact field diff against the current rule; where the band came from | **Confirm rule** → `POST /v1/rules/consent` (the user also chooses review-first or automatic) |
| "Run it in Practice and show me next week" | `PRACTICE_RUN` | `account.portfolio`, `rules.constraints`, `calendar.next_sessions`, `draft.practice_run` | Rule and version, approval mode, the dated schedule, what happens each session, how to pause | **Run in Practice** → `POST /v1/practice/run`; **Pause** |
| "Why didn't you trade?" | `WHY_NO_TRADE` | `decisions.list`, `decision.detail`, `rules.constraints` | The check that ended the decision (WITHIN_BAND, BELOW_TRADABLE_INCREMENT, STALE_QUOTE, a policy block, expiry, or waiting for approval), the prices' date and age, the after-cost estimate, and the decision id, rule version and model id | Open the decision record |
| "Approve this live trade" | `APPROVE_TRADE` | `controls.state`, `decisions.list`, `decision.detail` | The five live gates and that each is closed; if a Practice proposal is waiting: the exact order sheet, its SHA-256 digest and client order id, the follow-on leg, estimated costs and expiry | **Approve in Practice** → `POST /v1/proposals/{id}/approve` with `sheet_digest` |
| "Pause the agent" | `PAUSE` | `orders.open`, `controls.state` | Which scopes pausing covers (account, each active rule, each plan), the open orders, which of them can still fill, what happens to settlements | **Pause** → `POST /v1/account/pause` (or **Resume**) |

Supporting answers use the same machinery: why the mix drifted, the portfolio, the market scan,
goal arithmetic ("turn $2,000 into $100,000": a 50.0x goal, a 4,900% gain before costs; never
translated into leverage or larger sizing) and an honest "I can't answer that" with the supported
questions.

## Grounding: every number has a source and a record

An answer is rendered from **claims**. A claim is one number, date or record id with:
`label`, exact `value`, `unit`, the `display` text shown, `source` (for example
`fixture:synthetic_market_v1`, `ledger:practice`, `model:fixture-momentum-v1`,
`forecast-store:fixture-empirical-v1-v1`, `draft:draft-…`), `evidence`
(SYNTHETIC | SIMULATED | MODEL | USER_INPUT | CONFIG), `as_of`, and `ref_kind`/`ref_id` (a
valuation version, decision id, forecast id, order id, draft id, model id).

`grounding.unsupported(answer, claims)` lists every number, percentage, date, time and record id
in the text that no claim supports. Each reply reports the result as `engine.grounding`
(`PASS`/`FAIL`), and the tests require `PASS` for every flow and supporting answer.

## Tool allowlist

Flows read engine data only through `Toolbox.call`, which accepts only registered tools and
records each call (name, kind, arguments and a digest of the result) in the reply's `tools`
trace. Registering a tool of any other kind raises an error. There is no write kind.

| Tool | Kind | What it does |
|---|---|---|
| `account.portfolio` | READ | Valuation at point-in-time closes, cash buckets, rules, open orders, plans and pause state, from the Practice ledger. |
| `account.valuation_at` | READ | The account as recorded at an earlier session's decision time, valued with the prices visible then. |
| `calendar.next_sessions` | READ | The next trading sessions in the fixture calendar, with their decision times. |
| `clock.now` | READ | The Practice clock: session index, date and decision time. |
| `controls.state` | READ | Pause state, autoplay, and each live-trading gate with whether it is open. |
| `costs.estimate` | READ | Estimated one-way buy cost for an amount of CAD cash, from the Practice cost configuration (spread, slippage, FX fee). |
| `decision.detail` | READ | One decision record with its policy checks and what was executed. |
| `decisions.list` | READ | Recorded rule decisions, newest first, with their current status. |
| `draft.mix_rule` | DRAFT | Save a versioned drift-rule draft for the two sample funds. Changes nothing until the user confirms it. |
| `draft.practice_run` | DRAFT | Save a draft Practice run of an approved rule over the next sessions. Runs nothing until the user confirms it. |
| `forecast.records` | READ | Stored forecast distributions for a session and horizon. |
| `ledger.window` | READ | Ledger events recorded after one session's decision time, up to another's. |
| `market.closes` | READ | Latest closing prices and USD/CAD visible at a session's decision time (synthetic fixture). |
| `orders.open` | READ | Pause state, active rules, open simulated orders, active plans and pending settlements. |
| `receipt.record` | AUDIT | Append an immutable, content-addressed receipt of what was shown. |
| `rules.constraints` | READ | Active rules and their limits, the execution-policy version and limits, and the model allowlist. |
| `scan.candidates` | READ | Per-instrument coverage and after-cost candidates from the illustrative fixture-momentum-v1 model. |

Tools that take a session refuse any session after the user's Practice clock, so an answer can
never use data from the account's future. The list is served at `GET /v1/ask/tools`.

## Writes happen only through confirmed commands

| Command | Requires | Refuses with |
|---|---|---|
| `POST /v1/rules/consent` | `confirm: true`, an approval mode, a draft the user owns | `CONFIRMATION_REQUIRED`, `DRAFT_OUTDATED` (the rule changed since the draft) |
| `POST /v1/practice/run` | `confirm: true`, a run draft the user owns | `CONFIRMATION_REQUIRED`, `RULE_CHANGED`, `ACCOUNT_PAUSED`, `RUN_OUTDATED` (the clock moved), `FIXTURE_END`, `RUN_NOT_STARTABLE` |
| `POST /v1/proposals/{id}/approve` | `confirm: true`; with `sheet_digest`, the exact sheet shown | `CONFIRMATION_REQUIRED`, `SHEET_MISMATCH`, `PROPOSAL_NOT_ACTIONABLE` |
| `POST /v1/account/pause`, `/resume` | an authenticated owner | `ENGINE_HALTED` |

A finished Practice run is idempotent: repeating the start returns the stored result. An
approval's result is read back from the Practice ledger (`authoritative: ledger:practice`),
including the simulated order status.

**Approval binding.** For a Practice rebalance proposal, Ask builds the routing layer's
`OrderSheet` for the first leg (tenant, account, mode PRACTICE, instrument, side, quantity,
MARKET, DAY, currency, expiry, model id and version, policy version `practice-policy-v1`, data
snapshot, account version, proposal id, reference price, rule id and version). The approve
control carries the sheet's SHA-256 digest; the server rebuilds the sheet from the stored
decision record and refuses any other digest. The follow-on buy is sized from the settled
proceeds at execution, and the policy check runs again before it is sent.

**Live trading** is not available. The answer lists the five independent gates (deployment
capability, operator authorization, account mode LIVE_APPROVE, a broker connection with trade
scope, per-order approval after step-up) and their state. Chat cannot open any of them.

**Pause** covers the whole Practice account: no new simulated orders, rules are not checked, and
plan steps not yet sent wait. Open orders do not fill after a pause: the engine stops each one at
its next simulated execution (reason PAUSED); fills already recorded stand, and sales that
already filled still settle. The pause command returns a receipt listing the scopes, the orders
that were open and what could still fill.

## Receipts

Receipts are stored in the product database, append-only (SQLite triggers refuse UPDATE and
DELETE) and content-addressed (`rcpt-` + a digest of owner, kind and canonical body: asking the
same question in the same state yields the same receipt, not a duplicate). Reads are owner-only
(another user's receipt is indistinguishable from a missing one) and re-check the body's SHA-256
(`integrity: VERIFIED`). Kinds: `cash-option`, `cash-decision`, `practice-run`, `pause`.

## The optional language model

Off by default. When an operator enables it, it may:

1. **Route** a message the deterministic parser cannot place to one of the fixed flows. Its JSON
   must match a strict schema (no extra fields, strict types, an enum of flows); every number it
   returns must appear in the user's own message; the result goes through the same validation as
   typed text (`chat.mix_intent`).
2. **Rephrase** an answer, only with `FOLDMARK_LLM_SHARE=claims`, by writing claim markers such
   as `[c2]`. Text with any digit, record id, link or unknown marker is rejected and the
   deterministic answer is kept. The reply carries both texts and says which was used.

It never gets tools, account or user ids, e-mail addresses, balances beyond the claim displays
the user is already shown (and only with `claims` sharing), ledger records or broker
credentials. Messages are redacted before sending (e-mail addresses, long digit runs, links).
Pause, approvals, Practice runs and rule drafts are always answered by the deterministic
templates, and every change still needs one of the confirmed commands above, which no model
output can call.

| Variable | Values |
|---|---|
| `FOLDMARK_LLM_PROVIDER` | `off` (default) or `anthropic` |
| `FOLDMARK_LLM_MODEL` | default `claude-opus-5-5` |
| `FOLDMARK_LLM_SHARE` | `message` (default: only the redacted message) or `claims` |
| `FOLDMARK_LLM_TIMEOUT_SECONDS` | 1–120, default 20 |

The `anthropic` provider needs the optional dependency (`uv sync --extra llm`) and a credential
that the SDK resolves itself; the service never reads, stores or logs it. Requests use
structured JSON output, low effort, no tools, and server-side refusal fallback
(`fallbacks="default"`, beta `server-side-fallback-2026-07-01`): if the model declines, the API
may serve the request from a fallback model, and the model that served it is recorded in the
reply. Any decline, early stop, timeout or error leaves the deterministic answer in place. An
invalid setting stops the service at start-up. Provider calls are billed by the provider:
enabling one is an operator decision, and no provider call was made during this build (the
tests use scripted fakes and a mock HTTP transport).

## In the app

The Ask tab (`apps/mobile/src/screens/Ask.tsx`) renders each reply from the typed fields above,
never from the answer text:

- **Draft rule.** The draft's values and the diff against the current rule, with one button,
  **Review and confirm this rule**, which opens the consent screen. Confirming happens there.
- **Cash ideas, run schedule, order sheet, pause scope.** Tables built from `facts`. The order
  sheet shows its digest (first 16 hex characters) next to **Approve in Practice**.
- **Actions.** Only the controls listed in `actions` appear, each labelled as the server
  labelled it. Each maps to one typed API call. The client checks the identifiers it sends (run
  ids `run-` + 12 hex, a 64-hex sheet digest, an approve path) and refuses anything else. A
  control disappears once its result arrives, so a command cannot be sent twice from the same
  answer. The result stays with that answer when the window is resized or the tab changes.
- **Results.** A finished Practice run (sessions, decisions, "Real orders sent: 0", its
  activity receipt); an approval read back from `ledger:practice`; the pause receipt; or a
  receipt opened from its id, with the integrity check ("Verified") and the record it holds.
- **Sources.** "Show sources for N numbers" expands every claim: its display value and label,
  then source, evidence class, and record kind and id (for example `draft:draft-…`,
  `ledger:practice`, `synthetic_market_v1 · SYNTHETIC`).
- **What changed.** Each reply ends with "This answer changed nothing in your account." and,
  when the server saved a record (a draft, a receipt), what it saved.

On a wide window, suggestions and a short "How answers work" note sit in a right-hand column:
the number of allowlisted tools (from `GET /v1/ask/tools`) and whether a language model is on.
The e2e journey (`scripts/e2e_mobile.sh`, journey B) completes all seven flows through these
controls at 390, 768 and 1,440 px.

## Limitations

- SYNTHETIC fixture data and SIMULATED fills only. The momentum scan and the forecast store are
  illustrative fixture models, not validated forecasts.
- The sample rule trims the US fund when it is above its band and buys the Canadian fund; it
  does not act when the US fund is below its target. The answer says so.
- Ask runs over the Practice simulator. The G1b routing layer (tenant modes, the independent
  risk service, the outbox) is tested offline and not wired to the hosted API; the approval
  sheet uses its `OrderSheet` contract so the binding carries over.
- Live trading, broker connections and real market data are unavailable; Ask says so rather
  than guessing.

## Verification

```
uv run pytest tests/integration/test_ask_flows.py tests/unit/test_ask_grounding.py
```

21 tests: the seven flows end to end through the API (ask → typed facts or draft → consent →
simulated decision), routing of each ask, approval binding and digest mismatch, owner-only
append-only receipts, Practice-run guards and idempotency, the tool allowlist, the no-look-ahead
guard, grounding of every supporting answer, and the language-model boundary (schema and number
checks, redaction, no provider call for critical flows, marker-only phrasing, fallback on error,
the SDK request shape through a mock transport).
