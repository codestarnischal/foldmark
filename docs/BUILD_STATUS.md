# Build status: production build brief (gates G0–G5)

This file is the running checkpoint record for the production build brief
(`Foldmark_Claude_Live_Build_Prompt.md`, received 2026-12-07). Read it first when resuming work.
Each checkpoint names the exact command and its observed result. Evidence classes follow
`docs/GATES.md`: SYNTHETIC, REAL-HISTORICAL, PROSPECTIVE, PRODUCTION.

Standing limits, unchanged by the brief: no real order is submitted, no paid resource is created,
no secret is printed, and no live capability is switched on. Live order routing is built,
tested against a contract double, and kept off by a hard default. The Render demo stays a demo.

## Gate summary

| Gate | Status | Evidence | Blocked on (party / credential) |
|---|---|---|---|
| G0 Repository baseline | **met** | Section G0 below | none |
| G1 Engine and evidence | in progress: data plane, order routing and EXP-0004 preregistration done; real-data evaluation blocked | `tests/unit/test_dataplane.py` (17), `axiom dataplane`; `tests/unit/test_routing.py` (44), `axiom routing drill` (29/29); `tests/unit/test_execution_aware.py` (13), `axiom research eap-synthetic` | Licensed equity/ETF prices (operator: provider contract and key); broker sandbox (operator: SnapTrade partner keys) |
| G2 Ask and interface | **met (SYNTHETIC, web build)** | G2a: `docs/ASK_FOLDMARK.md`; `tests/integration/test_ask_flows.py` (9), `tests/unit/test_ask_grounding.py` (12). G2b: `scripts/e2e_mobile.sh` (52 on-screen checks, 3 of them comprehension checks, 0 page or console errors, 15 views at 390, 768 and 1,440 px); `docs/COMPREHENSION_TEST.md`; `design/ASSET_USAGE.md`; `docs/evidence/g2/contact-{390,768,1440}.jpg` | none for the Practice flows. An opt-in language provider needs an operator decision and a provider key (billed). Native iOS/Android runs need a simulator or device |
| G3 Cloud and security | **partly met**: G3a security controls and acceptance matrix done (loopback, SYNTHETIC). G3b infrastructure plan done: Terraform for `ca-central-1`, offline checker, signed release and reviewed deploy workflows, sourced cost map, draft targets, cutover/rollback runbook. **Not run:** `terraform validate`, the dry plans and checkov (Terraform could not be executed here), any AWS plan, apply or restore | `docs/SECURITY.md` (per-hop matrix; `axiom security acceptance` 56/56); `docs/CLOUD.md`; `docs/RUNBOOK_CUTOVER.md`; `uv run axiom infra check` (34/34 rules, 0 findings; `docs/evidence/g3/infra-check.json`); `uv run axiom infra cost` (`docs/evidence/g3/cost-*.json`); 85 infrastructure tests | Terraform execution for fmt, validate, dry plans and checkov (the CI `infrastructure` job or an operator machine). A staging run needs AWS accounts, a domain and a recorded approval for billed resources (operator). Real-endpoint TLS measurements need the deployed edge (operator) |
| G4 Live shadow | **not started: blocked**. Readiness recorded per requirement; no forward shadow report exists | `docs/LIVE_GATES.md` (G4 readiness and the required report); drills `shadow_sends_nothing`, `observe_places_nothing`, `read_only_adapter_has_no_submit_path`; `docs/CAPABILITY_MATRIX.md` | A licensed live feed (operator: market-data licence and key). A connected account (SnapTrade partner credentials; a user's view-only consent). Hosted runtime (operator: AWS accounts and approval; engineering: `LIVE_OBSERVE`/`LIVE_SHADOW` in the hosted runtime, R-ENG-1/2) |
| G5 Approved limited live | **NO-GO (written)**. All five live layers stay off; every owner is unassigned | `docs/LIVE_GATES.md` (decision, conditions, owners by role); drills `live_off_by_default` and `live_gates_each_veto`; Portfolio shows "Live trading: Off" | G4 first. Then: Canadian securities counsel; privacy counsel; SnapTrade production access and each brokerage's trade scope; a data licence covering live use; the operator's risk terms in a signed authorization; staffed on-call; an independent security review; the live path wired into the hosted API (engineering) |

## Checkpoint log

- **2026-12-07 G0.** Baseline re-run on commit `b474cd1`: `scripts/verify.sh` exit 0 in 36 s.
  The kit's post-quantum TLS proof of concept run as shipped and failed closed (system OpenSSL
  3.0.13). Its checks were ported to the interpreter's OpenSSL 3.5.9: 9/9 loopback transport
  scenarios pass, and ML-DSA-65 receipts and checkpoints verify and reject modification.
- **2026-12-07 G1a.** Canonical data plane (`src/axiom/dataplane/`): typed events with three
  UTC timestamps, origin and quality flags; append-only versioned SQLite store (triggers refuse
  UPDATE/DELETE); point-in-time reads on availability or ingestion time; split and dividend
  total returns; basis-mismatch detection; symbol history; delistings; session-aware
  freshness; FX; broker reconciliation; prioritized refresh plan. Real provider: Bank of
  Canada Valet USD/CAD replayed from the recorded 2026-12-04 snapshot (2,475 fixings,
  REAL-HISTORICAL; live requests are blocked by this container's network). The canonical
  coverage at fixture session 40 equals the E1 scan (5 fresh, 1 stale, 1 missing, 1 unknown).
  References verified by web search are in `docs/REFERENCES_VERIFIED.md`.
- **2026-12-07 G1b.** Order routing (`src/axiom/routing/`): per-tenant modes PRACTICE,
  LIVE_OBSERVE, LIVE_SHADOW and LIVE_APPROVE with per-mode order books; an independent
  deterministic risk service with an append-only decision journal (every veto reason kept);
  per-order approvals bound to the order sheet digest with step-up; a transactional outbox and
  hash-chained append-only order ledger; reconciliation of UNKNOWN orders before any resend;
  de-duplicated broker events; late fills; a persistent circuit breaker; a pause and kill switch
  held at the submit boundary; a shadow runner with no broker path; and live dispatch behind five
  independent default-off layers. `uv run axiom routing drill`: 29/29 scenarios pass against the
  contract broker double (offline). Contract and capability matrix: `docs/BROKER_CONTRACT.md`.
  Not wired to the hosted API yet (Practice there still uses the E1 simulator).
- **2026-12-07 G1c.** First research hypothesis preregistered as EXP-0004
  (`research/preregistrations/EXP-0004.yaml`): execution-aware hold / wait / buy / trim / exit
  scored by the incremental value of the filled outcome, 13 separately ablatable components,
  explicit nulls, fixed universe and periods, Holm corrections, prospective frozen-forecast
  protocol. Literature verified by web search (15 references; closest prior methods and exact
  differences recorded; novelty not claimed). `uv run axiom research eap-synthetic` reproduces
  the known answers of four synthetic regimes (abstain under a martingale, buy now under drift,
  wait under mean reversion, avoid adversely selected waiting under momentum);
  `tests/unit/test_execution_aware.py` (13). The real-data run is **blocked** on licensed daily
  OHLC + quote data (operator). Synthetic results are behaviour checks, not market evidence.
- **2026-12-07 G2a.** Ask Foldmark rebuilt as seven structured flows over an allowlist of typed
  tools (`src/axiom/api/ask.py`; 14 READ tools, 2 DRAFT tools, 1 AUDIT tool, no write kind):
  what changed (price, FX and trade effects from the ledger and point-in-time closes), cash ideas
  (ranked options with hold as an explicit choice, after-cost estimates, forecast ranges, one
  immutable receipt per option and per decision), keep-this-mix (typed draft with an exact diff),
  run in Practice (a dated schedule, then a confirmed run with an activity receipt), why no trade
  (bound to the decision record), approve (live gates listed and closed; the Practice proposal's
  exact `OrderSheet` with a digest the approval must match), and pause (scopes, open orders, what
  can still fill; the pause command returns a receipt). Every number in every answer is a claim
  with source, evidence class, as-of time and record id; `engine.grounding` reports PASS/FAIL.
  New confirmed commands: `POST /v1/practice/run`, digest-bound `POST /v1/proposals/{id}/approve`;
  new reads: `GET /v1/receipts/{id}` (owner-only, append-only, content-addressed),
  `GET /v1/ask/tools`. Optional language-model boundary (`src/axiom/api/llm.py`), **off by
  default**: routes only messages the parser cannot place (strict schema; numbers must be the
  user's; same validation as typed text) and, with `FOLDMARK_LLM_SHARE=claims`, rephrases by claim
  marker only. It has no tools; pause, approvals, Practice runs and drafts are always
  deterministic. The optional SDK adapter (`uv sync --extra llm`) requests server-side refusal
  fallback (`fallbacks="default"`). No provider call was made: tests use scripted fakes and a mock
  HTTP transport. `scripts/verify.sh` now installs that optional extra so the request-shape test
  runs. Observed: `scripts/verify.sh` exit 0 in 41 s; 310 tests pass (0 skipped); acceptance
  47/47; routing drill 29/29. The web interface for these flows is G2b.

- **2026-12-07 G2b.** The visual handoff (`Foldmark_Visual_Handoff.pdf` and its embedded
  `foldmark-assets.zip`) in the web build. The wordmark PNG heads every screen; the ribbon mark is
  the favicon and the compact mark; 8 of the 16 artwork frames are placed on their matching
  screens, and the other 8 are recorded as unused because their screens are not built
  (`design/ASSET_USAGE.md`). Layout by width: phone < 600 px, tablet 600–1,023 px, wide ≥ 1,024 px
  with a centred 1,160 px content area, two columns and tabs in the header. Sign-in: headline and
  fold on the left, the real email-code form on the right. Today: decision and action on the left,
  the river on the right, the ledger strip below; on phones the river sits between the summary and
  the ledger, and the action ends above the tab bar. Paused states swap the art for a plum band.
  Ask renders each typed reply (draft, tables, order sheet with digest, action controls, outcomes,
  sources). Copy fix found in review: paused Today no longer says the rule's last check ran.
  Observed: `npx tsc --noEmit` clean; `scripts/e2e_mobile.sh` exit 0, two journeys (A: sign-in by
  keyboard alone through approval, receipt, pause, autoplay and forecasts; B: a new account
  through all seven Ask flows using only the controls each answer offers), 49 on-screen checks,
  0 page or console errors, 15 views captured at 390, 768 and 1,440 px, every placed frame
  decoded before capture; `scripts/verify.sh` exit 0 in 70 s, 310 tests, acceptance 47/47,
  routing drill 29/29. Reduced contact sheets: `docs/evidence/g2/`. Not exercised: native
  iOS/Android builds (no simulator here), screen readers on devices.

- **2026-12-07 G3a.** Security acceptance matrix (`src/axiom/security/acceptance.py`,
  `uv run axiom security acceptance`, now a `scripts/verify.sh` step): 56 positive and negative
  rows, each observed when it runs, on loopback and SYNTHETIC data. Transport (13): the 9 G0
  scenarios plus a refused TLS 1.2 downgrade and mutual TLS for an internal workload (accepted
  with X25519MLKEM768; missing and revoked workload certificates refused). Identity (4),
  authorization (13: cross-tenant reads and commands, stale digest, outdated draft, outdated run
  plan, expired proposal, and four order-routing drill scenarios), receipts (4), keys (9),
  recovery (7) and incident (6). New controls: **incident shutdown** (`axiom ops incident
  open|clear|status`: revokes every session, voids unused codes, stops autoplay, refuses sign-in
  and commands with 503 `INCIDENT_SHUTDOWN`, idles the worker, survives a restart, needs a
  recorded clear; append-only log) and **signed backup and verified restore** (`axiom ops
  keygen|backup|restore|restore-drill`: SQLite online backup, ML-DSA-65 signed manifest, restore
  only into an empty directory, refused on an altered file, an edited or foreign-signed manifest,
  or a ledger whose hash chain fails at start-up). `axiom security probe HOST` measures a real
  endpoint's negotiated group; from this container it fails (`Name or service not known`: no
  direct DNS behind the intercepting proxy), so every real hop is listed as documented or not
  measured in `docs/SECURITY.md`, with AWS sources found by web search. Observed:
  `scripts/verify.sh` exit 0 in 65 s; 315 tests; acceptance 47/47; security 56/56; routing drill
  29/29.

- **2026-12-07 G3b.** Infrastructure for AWS `ca-central-1` as a reviewed plan; nothing applied.
  - *Part 1, commit `061dd43`.*
    - Terraform in `infra/terraform`: a root stack, nine modules, the staging and production
      settings in separate accounts, a state bootstrap and a credential-free dry-plan override.
    - CloudFront reaches an internal ALB through a VPC origin. The ALB uses a post-quantum
      hybrid policy and re-encrypts to the task on 8443.
    - `axiom infra check`: a dependency-free HCL reader and 34 rules, each shown to fire on a
      broken copy of the configuration.
    - App hardening: `Cache-Control` per path (`no-store` on `/v1`), and a redacting, query-free
      access log. The demo mailbox moved to POST: its ticket had travelled in a URL that CDN and
      load balancer logs keep. Plus `--tls-self-signed` for the task hop, and a fail-closed
      `axiom worker`.
  - *Part 2.*
    - Three GitHub workflows, every action pinned to a commit verified with `git ls-remote`:
      - CI: `verify.sh` and `lint.sh`.
      - Release: main only. It builds linux/amd64 with provenance and an SBOM, signs with a KMS
        key through cosign v2.6.6 without the public transparency log, and verifies.
      - Deploy: manual. It verifies the signature against the committed key, plans with a
        read-only role, runs `axiom infra check --plan`, then applies the saved plan after the
        environment's reviewers approve.
    - GitHub OIDC roles. The plan role's ReadOnlyAccess is paired with denies on every data read.
    - A cost map sourced from the public AWS Price List: 40 prices from 14 offer files, each with
      its SKU and offer version (`infra/pricing/prices.json`). `axiom infra cost` estimates each
      environment from its own tfvars and fails above the budget alarm:
      - staging: $98.18 a month running, $70.96 idle, $150 budget;
      - production: $213.44 running, $183.89 idle, $400 budget.
      - Checked by hand against the unit prices.
    - Found in review and fixed: the WAF kept sampled requests, whose headers include
      `Authorization`, and ReadOnlyAccess could read them. Sampling is off, the plan role is
      denied `wafv2:GetSampledRequests`, and LOG-1 and IAM-2 enforce both.
    - Found by this checkpoint's own verify run and fixed: a race in the G3a loopback TLS
      checks. Under CPU load the server's close reset the connection before the client read
      the `certificate_revoked` alert: 35 of 80 concurrent runs failed. The server now
      half-closes and drains first, and OpenSSL group configs are written atomically. 0 of 160
      runs fail; a regression test reproduces the old failure.
    - Docs: `docs/CLOUD.md` (what ran where, architecture, identities, caching, logs and
      redaction, spend caps, cost map, draft targets, unresolved provider requirements,
      operator steps C1–C4) and `docs/RUNBOOK_CUTOVER.md` (cutover, rollback, import, restore
      drill, migration reconciliation that refuses demo records). `docs/SECURITY.md` hops 2–4
      now match the Terraform.
  - *Observed.* `scripts/verify.sh` exit 0 in 45 s; 414 tests; acceptance 47/47; security 56/56;
    infra check 34/34 rules, 0 findings; routing drill 29/29. `scripts/e2e_mobile.sh` exit 0 in
    49 s, with 49 on-screen checks and 0 page errors.
  - *Not run here.* `terraform fmt` and `validate`, the offline dry plans and checkov: the
    session refused to execute Terraform and `uvx checkov`, and `registry.terraform.io` is
    blocked. They are pending in the CI `infrastructure` job. No AWS plan, apply, header check or
    restore was run: those need the operator's accounts and approval.
- **2026-12-07 G4/G5 and handoff.** Records for the gates this build cannot pass on its own.
  - `docs/LIVE_GATES.md`:
    - G4 readiness, requirement by requirement, with the party or credential each one waits for.
      It also specifies the forward shadow report: at least EXP-0004's 6 months and 200 decisions,
      with latency, coverage, outages, performance and operational readiness.
    - The written G5 NO-GO: the five live layers and their current state, what a user sees, and
      eleven conditions with owners by role. No owner is named, and an unnamed owner is a
      missing gate.
  - `docs/CAPABILITY_MATRIX.md`: every data, account, broker and service capability, split into
    offline, real feed or service, paper or sandbox broker, and production. Each cell gives its
    evidence or the party it waits for.
  - `docs/COMPREHENSION_TEST.md`:
    - a beginner flow and 14 questions, each with its answer and the exact on-screen text that
      answers it;
    - `tests/unit/test_comprehension_doc.py` checks that every quoted string is asserted by
      the e2e journey;
    - three journey A checks were added for the answers not yet asserted;
    - the moderated test with five beginners is specified, not run: it needs the operator.
  - *Observed.* `scripts/verify.sh` exit 0 in 44 s; 416 tests; acceptance 47/47; security 56/56;
    infra check 34/34 rules, 0 findings; routing drill 29/29; cost estimates unchanged.
    `scripts/e2e_mobile.sh` exit 0 in 45 s, with 52 on-screen checks and 0 page errors.

## G0 Repository baseline

### Commands and observed results (2026-12-07)

| Command | Observed |
|---|---|
| `git log -1` | `b474cd1` on `foldmark/e1-engine-slice` (tracks `origin/main` of the demo repository); clean tree |
| `scripts/verify.sh` | exit 0, 36 s: ruff clean; mypy clean; 204 tests pass; fixture hashes verify; backtest; scan; acceptance **47/47**; replay verifies the hash chain and every snapshot; forecast job run twice (65 jobs, then 0 new; 732 records, 602 scores) |
| `python3 -I reference/security/Foldmark_PQ_TLS_PoC.py` | exit 1: `RuntimeError: The temporary TLS server did not start.` The script calls the system `openssl` binary, which is OpenSSL 3.0.13 here (no X25519MLKEM768, no ML-DSA). Getting OpenSSL 3.5 for the command line meant running a binary downloaded from conda-forge; this build environment's safety policy refused that, and the download was deleted unrun |
| `uv run python -m axiom.security.pqtls` | exit 0 on the interpreter's **OpenSSL 3.5.9**: the same three transport checks as the PoC plus six more, 9/9 PASS (table in G3) |
| `uv run pytest tests/unit/test_security.py` | 11 passed: the transport matrix; ServerHello parsing; canonical JSON; ML-DSA-65 receipt sign/verify/modification; key rotation lineage and a forged rotation; checkpoint tail-truncation, reordering, edit and foreign-key detection; a KMS signer contract stub; AES-256-GCM envelope round trip, context binding, tamper, wrong key, rotation, 300 unique nonces; a KMS data-key contract stub |
| `scripts/e2e_mobile.sh` | last pass recorded 2026-12-07 at `b474cd1` (21 on-screen checks, 0 page errors); re-run at the G2 checkpoint (49 checks, three widths) |

Toolchain observed: Python 3.13.18 (uv-managed, OpenSSL 3.5.9 linked), uv 0.11.32, Node 22,
Ubuntu 24.04 container, system OpenSSL 3.0.13. New dependency: `cryptography` 51.0.1 (locked),
whose ML-DSA and ML-KEM support comes from its bundled OpenSSL.

### Network reachability from this build container

Package registries (PyPI, npm, conda-forge), `releases.hashicorp.com`, the public AWS Price List
(`pricing.us-east-1.amazonaws.com`, no account) and `git ls-remote` to github.com are reachable.
`www.bankofcanada.ca`, `registry.terraform.io` (the proxy refuses it with 403), GitHub release
downloads and the AWS service APIs are not. Outbound TLS passes through the sandbox's intercepting proxy, so a handshake measured from
here describes the proxy, not the remote service.

### Module map

| Path | Role |
|---|---|
| `src/axiom/data/`, `storage/` | Research data: provider adapters (Kenneth French library, FRED, Bank of Canada), raw snapshot store with hashes, validation, integrity audit, calendars |
| `src/axiom/features/`, `forecasting/`, `stats/`, `portfolio/`, `risk/`, `backtest/` | Research math: returns and features, distributional forecasts, inference and splits, estimators and optimizers, risk engine, cost-aware backtester |
| `src/axiom/experiments/` | Preregistered experiments EXP-0001..0003, governance (holdout ledger), reports |
| `src/axiom/execution/` | Practice engine: typed money, synthetic fixture market, policy gate, decisions, paper simulator, hash-chained ledger, forecast records (E3), session jobs |
| `src/axiom/api/` | FastAPI service: email-code auth, portfolio, deterministic chat, rules, proposals, orders, journal, pause, forecasts, background worker, static web client |
| `src/axiom/security/` | New: loopback hybrid-TLS checks, ML-DSA-65 receipts and ledger checkpoints, AES-256-GCM envelope encryption |
| `src/axiom/dataplane/` | New (G1a): canonical point-in-time event store, views, coverage, Bank of Canada FX adapter |
| `src/axiom/alpha/` | New (G1c): EXP-0004 execution-aware action values and synthetic known-answer markets |
| `src/axiom/routing/` | New (G1b): tenant modes, deployment and operator gates, risk service, approvals, outbox and order ledger, broker contract double, shadow runner, drill |
| `apps/mobile/` | Expo / React Native client; web build served by the API |
| `tests/` | 204 tests before this brief (unit, integration, acceptance); `tests/fixtures/synthetic_market_v1` |
| `research/`, `docs/` | Experiment records and gate evidence |
| `Dockerfile`, `render.yaml` | Public demo on Render (SYNTHETIC, demo sign-in, no broker) |

### Launch checklist (state at G0)

| Item | State |
|---|---|
| Clean checkout runs `scripts/verify.sh` without keys | yes |
| Local product: `scripts/foldmark.sh start` → http://127.0.0.1:8787 | yes (SYNTHETIC) |
| Hosted demo: https://foldmark-demo.onrender.com | live since 2026-12-07; demo only |
| Licensed market data for display, storage and prompts | **missing**: operator must choose and sign a provider agreement |
| Broker or aggregator production access (e.g. SnapTrade) | **missing**: provider approval and credentials |
| AWS account, budget and approved test context | **missing**: operator |
| Securities and privacy counsel review | **missing**: operator to engage qualified Canadian counsel |
| Live order capability | off; no live dispatch is reachable by default |
