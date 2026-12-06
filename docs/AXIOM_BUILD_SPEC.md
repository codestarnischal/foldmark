# Foldmark / AXIOM implementation specification

Use this alongside the root instructions and the original AXIOM brief. Work in order of dependency, beginning with one complete research and paper execution slice. A gate passes only with an observed result and a reproducible command or review record. Market data, proprietary forecasts, hosted services, broker credentials, and capital are external dependencies. Keep the product usable with deterministic fixtures while any of those approvals or dependencies are pending.

## 1. Deliverables and gates

| Gate | Build | Observable acceptance |
|---|---|---|
| E0. Bootstrap | Reusable repository layout, typed units, fixture manifest, locked toolchain | Clean checkout runs commands and tests without keys or broker access |
| E1. Engine slice | Daily causal ingest, simple signal, reference portfolios, risk checks, paper order and ledger | A known candidate, a no-trade decision and a stale block reconcile to the expected fixture balances |
| E2. Evidence | Point-in-time licensed provider, chronological evaluation, results and losses by period, cost and delay sensitivity | A reviewer can replay one report from its manifest, with a real-data evaluation distinguished from fixture output |
| E3. Decision service | Distributions, allocation, reason codes, audited forecasts, orders, and scheduled scans | Feasible decisions, reproducible forecast records and risk vetoes, safe restart and replay with no duplicate effect |
| P1. Working Practice product | Auth, sample portfolio, explainable scan and forecast, chat rule creation, approval, practice simulator, journal, stop control | Real client-to-service demo with an optional mock broker; no live trading capability |
| P2. Pilot readiness | Prospective paper evaluation, monitoring, incident response, authenticated multi-tenant staging, backups, export and deletion workflow | Prospective data meets preregistered release criteria, recovery tests work and access boundaries are checked |
| P3. Read-only public product | Provider approval and consent, legally reviewed offering, privacy notices, observability and support | Documented approval to deploy; evidence that exact provider scopes and displayed capabilities work |
| Later live assessment | Separate go/no-go package for manual entry and trade reconciliation | Explicit operator and user authorization, broker and jurisdiction review, risk acceptance, separate mode. No automatic live submission in this build. |

P1 can be tested on fixtures while real-data approvals are pending. Scope its claims and features to the evidence available. Production or live authorization cannot be inferred from an instruction to implement or test the software.

## 2. Repository and operational path

Preserve existing structure when compatible. In a blank repo start with the Python layout proposed in the original brief and keep module boundaries:

```text
src/axiom/                core engine, data, forecasts, portfolio, risk, backtest
src/axiom/execution/      typed proposals, paper orders, accounting, reconciliation
src/axiom/api/            sessions, portfolio, intent, approval, read models
tests/fixtures/           synthetic data, reference fills and outcomes
configs/                  data, experiment, strategy and risk examples
apps/mobile/              native UX after engine slices have acceptance evidence
research/                 experiment records, model registry, limitations
docs/                     architecture, evidence, risk, release and operations
design/                   approved UI references, tokens, logo assets
reference/                original brief and isolated security proof of concept
```

Make a task runner or CLI expose a local demo, test run, backtest and replay. Set actual names in the README once implemented. Provide exact reproducible install/start commands, pinned lockfiles, a versioned schema and migrations, synthetic seed and reset workflow, dummy-only configuration, and supported runtimes. Keep irreversible operations distinct from reset commands. Reset may only affect a clearly designated disposable local demo database. Use a modular service with a worker and an API layer when needed. Choose infrastructure after measuring the task. A local demo should work without a cluster, paid data, cloud keys, background hosting, or a hosted LLM.

Use a relational transactional ledger and immutable research snapshots with hashes. Store private records outside the repository. Split roles in modules or processes only where trust or availability gains justify the added complexity. Load-test the intended pilot universe, report scan latency and failure rates at measured scale, and use vectorized, incremental computation with data-provider rate limits. Calendar-aware workers can make broad daily scans and more frequent targeted refreshes when data rights, timestamp quality and measured latency allow. Keep requested universe, available universe, eligible symbols, fresh symbols, shortlisted candidates and unknown symbols visible as distinct counts.

## 3. Data and accounting conventions

Define these contracts before fitting models:

| Contract | Minimum content |
|---|---|
| Instrument and universe | Stable ID, symbol history, MIC/exchange, base/quote currency, asset class, point-in-time membership, tradability periods, adjustment convention |
| Observation | Source and snapshot, observed, available and ingested UTC timestamps, vendor revision or sequence, quality and correction flags, typed price/amount, currency |
| Feature row | As-of cutoff, exact inputs, feature/model schema version, missingness, valid session or horizon |
| Account snapshot | Owner/tenant, account and mode, currency cash buckets, reserved amounts, positions, source and reconciled version, freshness |
| Price event | Quote/bar semantics, venue or provider, source quality, clock, session state, sort ordering and sequence |
| Corporate action | Type, effective time, relevant dates, ratio or amount/currency, original vs revised source, deterministic ledger transform |

Use integer minor units or deliberately quantized Decimal for monetary accounting and explicit price/quantity units. Use floating point for scientific models after unit checks. Model shares, lots, FX, fees and portfolio returns explicitly. Specify CAD reporting and source currency per amount. Store UTC and present local or exchange timezone with label. Keep raw prices for simulated execution, adjusted returns for consistent total-return research, and ledger dividends/adjustments as their own events. Preserve the accounting identity and avoid double counting dividends, spreads, expenses or FX. Keep available cash, reserved cash and unsettled proceeds distinct. State how conservative broker or account-specific settlement restrictions are modeled. Fractional share eligibility, tax/account restrictions and commissions come from verified capabilities or explicit fixture assumptions.

Test out-of-order events, stale FX, revisions, unmatched IDs, split-adjusted holdings, dividends, symbol changes, currency conversion, delistings, holidays, shortened sessions, missing quote sides, and data gaps. When the data license or available history cannot support a question, expose the data limitation and preserve the blocked gate.

## 4. Research protocol and forecast outputs

1. Preregister hypothesis, economic rationale, universe, data vintages, horizon, execution assumptions, baselines, time splits, primary metric, acceptance threshold, multiple-test treatment, and rejection criteria. Record every assessed strategy. Save immutable manifest and config with timestamp, data hashes, code commit, software versions, random seed, and command.
2. Establish naive historical/zero-excess-return forecasts, passive hold, cash, target-weight rebalancing, and simple regularized, momentum/reversal or covariance-shrinkage methods appropriate to the horizon. Retain baselines even when their performance is disappointing. Compare wealth at the same currency, execution times, leverage/cash constraints, and cost assumptions.
3. Fit on information available at decision time. Use chronological train/validation/test partitions, purging where labels overlap and embargo appropriate to the holding horizon. Estimate transforms, filters, calibration, weights and thresholds within allowed folds. The final holdout stays untouched until the model, thresholds and reporting plan are frozen. Keep truly forward paper predictions as their own evidence.
4. Model conditional joint outcomes or defend a dependence approximation. Start with a simple empirical or regularized distribution, uncertainty bands, shrinkage covariance and calibration. Examine calibrated interval coverage, CRPS/log scoring when appropriate, Brier scores for events, effective sample size, net return, drawdown, turnover, risk exposure, uncertainty and benchmarks. Use dependent resampling or another justified inferential approach. Report costs, turnover, endpoints, confidence intervals, excluded data and negative results.
5. Add candidates as modular hypotheses. Consider factor-relative momentum/reversal, earnings and event signals using publication timestamps, volatility and liquidity, sector and FX relationships, regime-aware forecasts, and eventually order-book or spread signals where licensed timestamps and fill realism support them. Use separate horizons, equal tuning budgets, ablations, cost/delay tests, simple alternatives, and explicit failure conditions for each. Reject methods that add complexity without measured lift.
6. Produce a machine-readable forecast record for each decision: stable instrument ID, hold horizon and units, as-of and staleness, data coverage, gross mean and quantiles, evidence for calibration and its limitations, estimated costs, probability of positive net outcome when meaningful, downside, portfolio contribution, upcoming events and invalidation conditions. Never transform an 80% interval into a probability of profit. Mark unsupported numeric fields absent. Only present intervals as calibrated when measured coverage supports that label.

## 5. Portfolio decision and execution

Use simple, interpretable sizing first. Compare a constrained robust-growth objective from the original brief when the evidence justifies it:

```text
Choose weights w in the feasible set W to maximize:
  inf over justified predictive distributions Q
    E_Q[ log(1 + wᵀ R − C(w, previous_weights)) ]
```

Define R as same-horizon simple asset and cash returns in the reporting currency and C as cost as a fraction of current portfolio wealth. Check strictly positive wealth on modeled support or select a well-defined alternative. Use stress limits, capacity, uncertainty, concentration, cash and rounding checks. Compare new candidates against the current portfolio and cash, including the marginal impact of risk and costs. A robust result can be to do nothing. Use transparent reason codes such as `COST_EXCEEDS_EDGE`, `STALE_QUOTE`, `INSUFFICIENT_SETTLED_CASH`, `OUTSIDE_POLICY`, and `REGISTRY_MODEL_UNAVAILABLE`. Keep unvalidated models in research.

Execution invariants:

- Propose using an immutable snapshot and current-policy reference with expiry. Paper simulation uses the first feasible event after the decision, including configurable delay, costs, volume/capacity and non-assumed limit fills. Bar extremes only are insufficient proof of an actual fill. Attribute estimated and simulated realized slippage distinctly.
- The policy gate checks user/mode/account, auth and consent, proposal or standing rule scope, data freshness, model allowlist, account version, pause state, liquidity, drawdown trigger, exposure and available capital. A pause-after-losses threshold blocks subsequent submissions. It does not cap the loss that can occur on existing positions.
- Give commands idempotency keys scoped to tenant and mode. Persist reserves and authoritative order/fill transitions transactionally. Use a durable outbox or equivalently safe mechanism for cross-process events. Rechecks at an execution boundary must guard races with pause, fills and stale snapshots. Distinguish `PENDING`, `OPEN`, `PARTIAL`, `FILLED`, `CANCEL_PENDING`, `CANCELED`, `REJECTED`, `EXPIRED`, and `UNKNOWN` where relevant. Canceling remaining quantity cannot undo fills. Reconcile incomplete states before retries.
- Report broker mode, transaction ID, quantity, fees, remaining quantity, input timestamps, signal and policy versions, and financial before/after state. Display estimated costs before the order and charged/simulated costs after it. No part of the mobile app or chat provider sets fill state.
- Use stable mathematical invariants in tests. In the onboarding acceptance fixture start with CAD $2,000 and US holdings worth CAD $1,140. Simulate selling CAD $140 of the sample US fund and buying CAD $139.70 of a Canadian fund, with CAD $0.30 in combined costs and no other price changes. Expected portfolio value is CAD $1,999.70, US exposure is CAD $1,000 or about 50.01%, and cash, fees and quantities reconcile under the fixture's stated settlement behavior. If the simulator requires proceeds to settle before the second leg, assert the intermediate pending state and process a separate settlement event. The example is a ledger test.

## 6. API and product experience

Choose route names consistent with the existing code. Define a versioned client contract for the following capabilities:

| Surface | Read or command | Required result |
|---|---|---|
| Auth | Request code, verify, refresh/logout | Email verification session and bounded retries; local inbox in demo |
| Connections | Preview scopes, begin read-only link, callback, status, revoke | Provider-authorized scopes, ownership, reconnect and revocation state |
| Portfolio | Snapshot, exposure, cash, performance, what-if, underlying fund overlap | CAD basis, timestamp, data coverage, mode and illustrative vs observed values |
| Today | Covered markets, noteworthy changes, sourced events, active mode | Small set of actionable items and trustworthy freshness state |
| Forecasts | Request forecasts and explanations | Typed evidence details plus plain-language summary bound to the same record |
| Chat | Query facts or draft rule | Structured intent and idempotent draft only; require confirm for changes |
| Rules | Preview, consent, activate, revoke, pause | Exact version and diff, explicit mode, current state and audit ID |
| Orders | View proposal, acknowledge, execute in simulator, check/cancel open order | Mode, policy result, quantities, confirmed status and traceability |
| Journal | Show decision/fill events, explain hold, weekly attribution, export | Separate deposits from market return and costs; expose source/metric lineage |

Every action should work through its intended client and API. Return both structured error codes and readable recovery options. Scope every operation to authenticated ownership on the server. If an app screen lacks real data, preserve the mode and say what is missing. Use Demo, Practice, observe-only and future manually assisted live controls distinctly. The fixture demo has a local deterministic chat parser, mailbox, sessions and repeatable simulator. An opt-in LLM adapter can expand intent parsing and explanation under schema validation, context redaction, timeouts and source constraints. Use minimum necessary metadata and prevent raw portfolio data from being sent to an optional provider by default. Require user confirmation to save changes and validation before scheduling.

Read the design screens as a flow. A complete app includes account creation with code verification, optional sample or broker path, introductory example, app tabs, typed rule preview, practice execution, trade and decision receipt, pause and resume. Then add day-to-day portfolio insights. Build reusable layout, typography, accessibility and testable state transitions. Keep the data in the engine and adapters. A screenshot with a label or an unimplemented button remains a reference.

## 7. Security and operations

- Build tenant isolation into schema and service layer. Authenticate every private request; validate owner, mode and scopes. Use cross-tenant, expired-session, replay, and revoked-token regression tests. For email codes use server-side expiry, single use, protected verifier storage, bounded retries and sends, minimal logging, and neutral account discovery behavior. A local mailbox is a demo dependency and cannot be exposed in production.
- Keep brokerage token exchange, encrypted token storage, account synchronization and revocation server side. Review secret lifecycle and dependency provenance, logs, backups, deletion, export, retention, error alerts and recovery. Use a reputable managed KMS if approved; test envelope encryption with unique nonces and context binding using approved libraries. Never roll custom cryptography.
- Protect first-party service links with TLS 1.3. For eligible infrastructure, prove hybrid `X25519MLKEM768` with strict negotiation tests and measurement. Verify production certificate authentication separately. The bundled demo's ECDSA certificate is classical. Validate partner TLS per endpoint and differentiate its capabilities in any security representation. The hybrid demo protects an explicitly tested link. Do not imply all clients, partner connections or authentication are post-quantum.
- If hardening audit integrity with ML-DSA, sign canonical versioned receipt/checkpoint bytes using a vetted implementation and separate key. Verify original and altered records, key rotation, verifier compatibility, ordering and retention before calling the audit chain auditable. Signed bytes alone do not establish ordering, completeness, or append-only storage.
- Track freshness and provider skew, scheduled job lag, stale or blocked/rate-limited scans, unsupported symbols, rejected orders, auth anomalies and reconciled vs unreconciled ledgers. Prefer compact structured redacted health and diagnostics, with per-tenant alerts. Test service restart with open positions, dry-run recovery and restore from backup. Maintain owner-visible pause and support triage, plus a record of model rollbacks and open failures.
- Before an authorized public launch engage qualified legal review for Canadian securities, privacy and data licensing implications and obtain provider production access. Verify brokerage scopes and supported account behaviors using current documentation. Do not infer a product registration or exemption from view-only architecture, manual review or AI labels. Stage by real capabilities. Keep app-store disclosures, pricing/billing decisions and legal terms contingent on operator approval. Measure users' ability to understand and reproduce an agent decision, the completion of a first Practice rule, and retention to a weekly review. Avoid using trade frequency as a success condition.

## 8. Verification evidence and handoff

Maintain a Markdown gate summary with one row per implemented capability, the exact command or review, result and remaining dependency. Use finance-specific benchmarks and signed-off risk parameters for real evidence. Use synthetic fixtures for known-answer tests. Add tests for as-of leakage, trigger math, no same-close execution, multi-currency ledger invariants, partial fills, snapshot version changes, insufficient cash, canceled remaining quantity, stale prices, idempotency, worker restart, consent changes, user pause, expired proposals, and unauthorized or cross-tenant access. Test a sample user journey from sign-up to reviewing a practice decision in the app with a running backend. Record what was genuinely exercised versus simulated through a fixture.

At each handoff list implemented files and interfaces, invocation commands, observed results, evidence classification, unresolved gates and reversible assumptions. Keep working on the next authorized dependency until a real blocker or release gate requires a decision.

## Primary references to verify before relying on external capabilities

- Claude Code project instructions and memory. https://code.claude.com/docs/en/memory
- Expo Router documentation. https://docs.expo.dev/router/introduction/
- FastAPI documentation. https://fastapi.tiangolo.com/
- SnapTrade broker access guide. https://docs.snaptrade.com/docs/broker-access-guide
- SnapTrade connection portal scope and auth. https://docs.snaptrade.com/docs/implement-connection-portal
- CSA Staff Notice 31-342 on online advice. https://www.osc.ca/sites/default/files/pdfs/irps/csa_20150924_31-342_portfolio-managers-online-advice.pdf
- CSA Staff Notice and Consultation 11-348 on using AI systems in capital markets. https://www.osc.ca/sites/default/files/2024-12/csa_20241205_11-348_artificial-intelligence-systems-capital-markets.pdf
- NIST FIPS 203 for ML-KEM. https://csrc.nist.gov/pubs/fips/203/final
- IETF RFC 10024 for hybrid TLS key agreement. https://www.rfc-editor.org/rfc/rfc10024.html
- NIST FIPS 204 for ML-DSA. https://csrc.nist.gov/pubs/fips/204/final
- NIST SP 800-38D for authenticated encryption using GCM. https://csrc.nist.gov/pubs/sp/800/38/d/final
- Bailey, Borwein, López de Prado and Zhu on backtest overfitting. https://doi.org/10.21314/jcf.2016.322
