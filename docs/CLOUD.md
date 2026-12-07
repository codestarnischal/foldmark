# Foldmark on AWS `ca-central-1`: design, costs, targets and operator steps

**Status: a reviewed design that has not been applied.** No AWS account, resource or Terraform
state exists for Foldmark. This build never ran `terraform plan` or `apply` against AWS. The
public demo stays on Render until an operator authorizes the cutover in
`docs/RUNBOOK_CUTOVER.md`. Every paid change (creating either environment, turning on the
database, WAF or a second NAT gateway, raising a budget) needs explicit operator approval first.

The configuration lives in `infra/terraform`:

- `bootstrap/` holds the state bucket and key, run once per account.
- `stack/` is one environment.
- Nine modules: network, keys, bucket, certificates, service, database, edge, operations, ci.
- `envs/staging` and `envs/production` hold each environment's settings.
- `dryrun/` is a credential-free override for offline plans.

The checks and estimates in this file are rerun with:

```bash
uv run axiom infra check                 # 34 reference, security and cost rules; no Terraform, no AWS
uv run axiom infra cost --env staging    # monthly estimate from the committed price snapshot
uv run axiom infra cost --env production
uv run axiom infra prices                # refresh the snapshot from the public AWS Price List
infra/scripts/lint.sh                    # + terraform fmt, offline dry plans, checkov (needs Terraform)
```

## 1. What ran in this build and what did not

| Check | Where it ran | Result |
|---|---|---|
| `axiom infra check`: 34 rules over 109 resources in 10 modules | This build container; `scripts/verify.sh`; CI `infrastructure` job | **PASS**, 0 errors, 0 warnings (`docs/evidence/g3/infra-check.json`). Each rule's test breaks a copy of the configuration and expects that rule to fire (`tests/unit/test_infra_policy.py`) |
| `axiom infra cost` for both environments | This build container; `scripts/verify.sh` | Both within budget (section 6). Evidence: `docs/evidence/g3/cost-staging.json`, `cost-production.json` |
| Price snapshot (`axiom infra prices`) | This build container, against the public AWS Price List (no account) | 40 prices from 14 offer files, retrieved 2026-12-07T21:07:17Z (`infra/pricing/prices.json`) |
| Workflow structure (`tests/unit/test_workflows.py`) | `scripts/verify.sh` | Pass. Every action is pinned to a commit verified with `git ls-remote` against the action's tag |
| `terraform fmt`, `terraform validate`, offline dry plans of both environments | **Not run here.** The session refused to execute the Terraform binary, and `registry.terraform.io` was blocked by the network policy | **Pending**: `infra/scripts/lint.sh` in the CI `infrastructure` job on a GitHub runner, or an operator machine |
| checkov 3.4.14 | **Not run here.** The session refused `uvx checkov` | **Pending** (same CI job). Each `#checkov:skip` in the modules states its reason |
| A real `terraform plan` against an AWS account | Needs accounts and credentials (steps C1–C2) | **Pending (operator)** |
| Apply, CDN and origin header checks, restore drill, latency and availability measurements | Needs an applied staging environment | **Pending (operator authorization)** |

Pinned versions were checked against their publishers but not executed here:

- Terraform 1.17.3 ([releases.hashicorp.com/terraform](https://releases.hashicorp.com/terraform/)).
- The `hashicorp/aws` provider 6.75.0 ([releases.hashicorp.com/terraform-provider-aws](https://releases.hashicorp.com/terraform-provider-aws/)). `.terraform.lock.hcl` is written by the first `terraform init` and is not in the repository yet.
- checkov 3.4.14 (PyPI).
- cosign v2.6.6. It is v2 because the v3 line dropped the `--tlog-upload` option that the release workflow uses.

## 2. Architecture

```
viewer ── HTTPS (TLS 1.2+; hybrid X25519MLKEM768 when the viewer offers it) ──> CloudFront
          WAF web ACL (production): per-IP rate limit + two AWS managed rule groups
          /v1/*  CachingDisabled; all viewer headers except Host reach the origin
          /*     CachingOptimized; the app's Cache-Control decides (section 4)
                    │  VPC origin, HTTPS only
                    ▼
          internal ALB (app subnets; ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09)
                    │  HTTPS :8443 to the task (certificate generated at task start)
                    ▼
          ECS Fargate app task: `axiom serve` with the in-process engine worker
          research task: EventBridge Scheduler, one task, off by default
                    │                                   │
                    ▼                                   ▼
          RDS PostgreSQL 17 (production only;        S3: raw, research, backups, audit,
          data subnets, IAM auth, TLS 1.3)           logs, edge-logs, trail (one purpose each)
```

- **Accounts.** Staging and production live in **separate AWS accounts**. Each account has its own
  state bucket, keys, roles and budget. Only staging builds and signs images
  (`enable_release = true`); production receives promoted, signed images (section 9).
- **Network.** One VPC per environment with three subnet tiers per availability zone:
  - public, which holds only the NAT gateways;
  - app, which holds the tasks and the internal load balancer;
  - data, which holds the database.

  S3 traffic uses a gateway endpoint. Outbound HTTPS from the tasks goes through NAT: one gateway
  in staging, shared by every zone (cheaper, less available), and two in production. Production
  records rejected flows in VPC flow logs.
- **Edge.** CloudFront reaches the load balancer only through a VPC origin; the load balancer has
  no public address. Its security group admits HTTPS from the CloudFront origin-facing prefix
  list (step C3). Once the VPC origin exists, it admits only the CloudFront-managed group, which
  limits it to this account's distributions (step C4).
- **Run modes** (`app_mode`):
  - **`demo` (staging).** The current build: SYNTHETIC data, demo sign-in, SQLite on the task's own
    storage. That storage is lost at every deployment. It is the build Render runs, hosted in
    `ca-central-1` so the real hops can be measured.
  - **`pilot` (production).** Fails closed with the current build, which refuses any environment
    other than `demo`. It stays closed until R-ENG-1 to R-ENG-3 are delivered.

### Engine requirements before a pilot (R-ENG)

| ID | Requirement | Why the pilot needs it | Status |
|---|---|---|---|
| R-ENG-1 | Product and engine state on PostgreSQL (IAM authentication, `sslmode=verify-full`), replacing SQLite | State must outlive a task and be shared by more than one task. A read-only root file system needs it too | Not built: the stores are SQLite. The stack refuses more than one app task or any worker task until `shared_store_ready = true` |
| R-ENG-2 | A separate engine worker process (`axiom worker`) sharing the store through an outbox, with a backlog metric and alarm | Restarts and deployments must not stop scheduled engine work; the API and worker need separate roles | Not built: `axiom worker` exits with a refusal; the worker runs inside `axiom serve` |
| R-ENG-3 | E-mail delivery for passwordless sign-in (for example Amazon SES with a verified domain) | The demo shows codes in a demo mailbox, which must never exist outside `demo` | Not built |

## 3. Identities and least privilege

| Role | Can do | Trusted by |
|---|---|---|
| Task execution | Pull this environment's repository only; write task logs; read the named `app_secrets` only | ECS tasks |
| `app` (API) | Append audit records; **encrypt only** with the broker-token key; verify signatures; connect to the database as the API user | ECS tasks |
| `worker` | **Decrypt** broker tokens; sign checkpoints and backup manifests with the ML-DSA key; write and list backups; connect as the worker user | ECS tasks |
| `research` | Read licensed raw data; read and write the research bucket | ECS tasks |
| Scheduler | Run the research task definition only; pass the research roles | EventBridge Scheduler |
| CI `plan` | `ReadOnlyAccess`, plus explicit denies on data reads: object contents outside the state objects, log events and queries, WAF request samples, secret values, parameters and table items | GitHub OIDC tokens from this repository |
| CI `release` (staging) | Push to the repository's registry; `kms:Sign` with the image-signing key | GitHub OIDC tokens from `refs/heads/main` only |
| CI `deploy` | `AdministratorAccess`, sessions of at most one hour | GitHub OIDC tokens from the protected environment (`aws-staging` or `aws-production`) only |

There are two managed-policy attachments, and `axiom infra check` (IAM-2) refuses any other:

- **`AdministratorAccess` on `deploy`.** Terraform creates roles, keys, networks and databases, so
  apply needs broad rights. The controls are around it:
  - The role is reachable only from a GitHub environment with required reviewers.
  - Every call is in CloudTrail.
  - Production is a different account.
  - The plan is made and checked (`axiom infra check --plan`) before a reviewer approves the apply.
- **`ReadOnlyAccess` on `plan`.** Terraform must read every resource it manages. ReadOnlyAccess also
  reads data, so the inline `no-data-reads` policy denies the data-reading actions, and the checker
  requires those denies.

No task role holds an AWS managed policy. No role policy allows `*` actions or uses `Not*`
elements. A wildcard resource appears only where AWS requires it, such as
`ecr:GetAuthorizationToken` (IAM-1). Key policies use `*` to mean the key itself. Task shells
(`enable_execute_command`) are off.

## 4. Data protection, caching and logs

**Storage.** Every bucket is:

- private, with Block Public Access on and ACLs disabled;
- versioned and encrypted with its purpose's KMS key;
- reachable only over TLS (a bucket policy denies non-TLS requests);
- covered by an explicit retention rule (`raw_retention_days`, `backups_retention_days`,
  `access_log_retention_days`, `trail_retention_days`).

The database, when enabled, has these settings:

- in the data subnets, not publicly accessible;
- encrypted with the database key, with deletion protection and a final snapshot;
- `rds.force_ssl` and TLS 1.3 minimum;
- the `rds-ca-ecc384-g1` CA, with IAM database authentication;
- 14 days of automated backups in production, multi-AZ.

**Object Lock** is off. Only the audit bucket accepts it, and only with a recorded approval
reference: the `audit_object_lock.approval` variable must be non-empty. Before anyone sets it, the
operator names owners for four things:

- **The retention period.**
- **Privacy deletion.** A locked object cannot be deleted for a correction or erasure request, so
  only audit records that legally must be kept may go there.
- **Key recovery.** Locked objects are useless if their KMS key is lost.
- **Legal holds.**

Governance mode is the default.

**Caching.** The app sets `Cache-Control` per path (`src/axiom/api/logs.py`), and CloudFront
follows it:

| Path | App header | CloudFront behaviour | Effect |
|---|---|---|---|
| `/v1/*` (private portfolio and account data) | `no-store` | Managed CachingDisabled policy; origin request policy AllViewerExceptHostHeader | Never stored in a shared or browser cache. `Authorization` reaches the origin; `Host` does not, so the origin certificate matches the origin name |
| `/_expo/static/*` (content-hashed bundles) | `public, max-age=31536000, immutable` | Managed CachingOptimized policy | Cached at the edge and in browsers for a year; a new build has new file names |
| Every other web path (`/`, `index.html`, icons, errors) | `no-cache` | CachingOptimized | Revalidated, so a deployment is seen at the next load. The managed policy's minimum TTL is 1 second, so the edge may serve a public page for up to a second; never used for `/v1` |

**Logs, request bodies and redaction.**

- **What the access logs record.** CloudFront standard logs (edge-logs bucket, cookies excluded)
  and load balancer access logs (logs bucket) record full URLs, query strings included. So no
  secret may travel in a URL. The demo mailbox now takes its ticket in a POST body: the ticket used
  to be in the query string, where these logs would have kept it (fixed in G3b part 1).
- **What no log records.** Neither CloudFront, the load balancer nor the app logs request or
  response bodies.
- **App logs.** The app writes JSON lines to CloudWatch Logs, encrypted with the logs key and kept
  for `log_retention_days`. Access lines carry only the method, the path without its query, the
  status and the duration. A formatter redacts e-mail addresses, bearer tokens and code, ticket,
  token, secret, password and API-key values from every line, exception text included.
- **WAF.** The WAF publishes metrics only. Request sampling is off because AWS keeps sampled
  requests with their headers, `Authorization` included. The CI plan role is also denied
  `wafv2:GetSampledRequests`. Both are enforced by the checker (LOG-1, IAM-2).
- **CloudTrail.** A multi-Region account trail with log-file validation, encrypted with the audit
  key. It records management write events and object writes to the audit bucket.

**To verify after the first staging apply.** Run these from an ordinary network, not this build
container:

```bash
curl -sI https://<app_domain>/_expo/static/<a bundle>   # cache-control immutable; x-cache "Hit" on the second request
curl -sI https://<app_domain>/v1/health                 # cache-control no-store; x-cache never "Hit"
curl -sI https://<origin ALB DNS name>                  # must not connect from the internet (internal ALB)
uv run axiom security probe <app_domain>                 # viewer TLS version and key-exchange group
aws elbv2 describe-ssl-policies --names ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09 --region ca-central-1
```

Then read one CloudFront log file, one load balancer log file and one app log stream. Confirm that
no cookie, `Authorization` value, sign-in code or e-mail address appears in any of them.

## 5. Spend caps

| Cap | How |
|---|---|
| Runaway spend overall | `aws_budgets_budget`: alerts at 50, 80 and 100 % of actual spend and when the forecast passes 100 %. Staging $150, production $400 a month (`monthly_budget_usd`, validated to at most $5,000). `axiom infra cost` fails when its estimate exceeds the budget, and `scripts/verify.sh` runs it |
| Runaway deployment spend | The ECS deployment circuit breaker rolls back a failing deployment. A deployment runs at most 100 % of tasks in demo and 200 % with a shared store. `app_desired_count` is at most 1 until the shared store exists, then 4 |
| Worker and task sizes | `app_cpu` and `worker_cpu` are 256–2,048 units; memory is 512–4,096 MiB. Research tasks are at most 4 vCPU and 8 GiB. `worker_desired_count` is 0 until the shared store exists, then at most 2 |
| Queue backlog | No managed queue exists in this build. Engine jobs live in the app's job table, and a rerun adds nothing (`axiom forecast` twice). The research schedule starts exactly one task, with at most 2 retries and no flexible window, so it cannot fan out (COST-1). R-ENG-2's outbox must ship with a backlog metric and alarm |
| Query costs | Nothing in the stack bills per query (no Athena, Redshift or OpenSearch). The database instance class is an allowlist (`db.t4g.micro` to `db.m7g.large`). Storage autoscaling stops at 100 GiB; 500 GiB is the hard ceiling and needs an operator decision. Log queries are denied to the CI plan role |
| Storage growth | ECR keeps the newest 50 images. Every bucket and log group has a retention period. Multipart uploads are aborted after 7 days |
| Edge | `price_class` is `PriceClass_100` or `PriceClass_200`. The WAF rate limit is 100–20,000 requests per 5 minutes per IP |

## 6. Cost map (estimate, not a quote)

These are AWS on-demand **list prices in USD** for `ca-central-1` (CloudFront, WAF and Route 53
are priced globally). They exclude tax, support, credits, free tiers and discounts. Every price comes from
`infra/pricing/prices.json`, which records each price's offer file URL, offer version and SKU.
The snapshot was retrieved 2026-12-07T21:07:17Z from the public
[AWS Price List bulk API](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json),
which needs no account. The resource counts come from the Terraform itself:

- KMS keys: six purposes, the ML-DSA key, the release key when `enable_release` is set, and the
  state key.
- Alarms: four, plus two with a database.
- Instance sizes and counts: each environment's `terraform.tfvars` over the stack defaults.

| Monthly USD | Staging | Production |
|---|---:|---:|
| Fargate app task (0.5 vCPU, 1 GB, x86, 730 h) | 19.82 | 19.82 |
| NAT gateways (1 / 2) + their public IPv4 addresses | 40.15 | 80.30 |
| NAT data processed (15 GB) | 0.75 | 0.75 |
| Internal load balancer + 0.1 LCU | 18.71 | 18.71 |
| CloudFront: 30 GB out, 1.5 M HTTPS requests | 4.05 | 4.05 |
| WAF: web ACL, 3 rules, 1.5 M requests | n/a | 8.90 |
| RDS PostgreSQL `db.t4g.small` multi-AZ + 20 GB gp3 | n/a | 56.18 |
| Secrets Manager (the RDS master-user secret, priced as a normal secret) | n/a | 0.40 |
| KMS: keys (9 / 8) + requests | 9.75 | 8.75 |
| S3 (20 GB, 200 k PUT, 1 M GET) + ECR (10 GB) | 3.04 | 3.04 |
| CloudWatch: logs, flow logs, alarms, metrics | 1.87 | 12.50 |
| CloudTrail data events (50 k) | 0.05 | 0.05 |
| **Running** (one task, the usage below; rows are rounded, totals are not) | **98.18** | **213.44** |
| **Idle floor** (no task running: everything not usage-driven) | **70.96** | **183.89** |
| Budget alarm | 150 | 400 |

Read the table this way:

- **The idle floor is most of the bill.** Staging costs about $71 a month with nothing running:
  the NAT gateway with its address is $40.15 and the load balancer $18.07. Removing the NAT
  gateway would need VPC interface endpoints for every AWS API the tasks call. The endpoints are
  billed per hour per zone, so at this size the NAT gateway is the simpler choice. The trade-off
  should be revisited with real traffic.
- **Production's extra cost.** The database, the second NAT gateway, Container Insights and the WAF
  account for the difference from staging.
- **Usage assumptions.** These are not measurements (`Usage` in `src/axiom/infra/costs.py`):
  - 15 GB through NAT;
  - 0.1 LCU;
  - 30 GB and 1.5 M requests at the edge, 70 % from Canadian edges;
  - 2 GB of app logs, plus 1 GB of Container Insights logs and 30 metrics in production;
  - 1 GB of flow logs;
  - 20 GB of S3 with 200 k writes and 1 M reads;
  - 200 k symmetric and 10 k asymmetric KMS requests;
  - 10 GB of images;
  - 50 k trail data events.

  Ten times that usage (traffic, logs, S3 and KMS requests, NAT data) adds about $79 a month in
  staging and $88 in production. Most of it is CloudFront, S3 requests and log ingestion (the same
  command with a scaled `Usage`).
- **Not priced.** These items are free at this size or are not usage the stack creates:
  - ACM certificates;
  - the CloudFront VPC origin;
  - the S3 gateway endpoint;
  - EventBridge Scheduler (the research schedule is off);
  - SNS e-mail alerts;
  - AWS Budgets;
  - management events on the first trail;
  - data transfer from AWS origins to CloudFront;
  - RDS backup storage up to the database's size;
  - tax and AWS Support.

  KMS charges for retained versions of rotated keys. The six symmetric keys rotate yearly, so
  check the [AWS KMS pricing page](https://aws.amazon.com/kms/pricing/) for years after the first.
- **Refresh before a decision.** Run `uv run axiom infra prices`, then `axiom infra cost`.
  `scripts/verify.sh` reruns the estimate offline on every run.

## 7. Draft service targets (to be measured in staging; not commitments)

| Target | Staging (`demo`) | Production pilot (draft) | How it is watched or tested |
|---|---|---|---|
| Latency | Measure only | p95 at the load balancer ≤ 1.0 s for `/v1`, over 5-minute windows | `latency_p95` alarm (3 periods). Replace 1.0 s with the staging baseline plus a margin before the pilot |
| Errors | Measure only | ≤ 5 target 5xx responses per 5 minutes; no ERROR log lines | `target_5xx` and `app_errors` alarms |
| Availability | Best effort. One task; a deployment stops the old task before starting the new one, so each deployment is an outage of a few minutes and resets the demo data | 99.5 % a month for `/v1/health` through CloudFront (about 3.6 h of downtime allowed). Reachable only after R-ENG-1/2 permit two tasks and rolling deployments; the database is multi-AZ | `unhealthy_targets` alarm. An external probe is to be chosen by the operator |
| Recovery point (RPO) | None. The data are SYNTHETIC and reset on each deployment | ≤ 15 minutes (RDS point-in-time restore inside the 14-day backup window), plus signed backups with ML-DSA manifests | The restore drill in `docs/RUNBOOK_CUTOVER.md`, first in staging. Observed locally: `axiom ops restore-drill` (7 steps) |
| Recovery time (RTO) | Redeploy (minutes) | ≤ 4 hours: restore to a new instance, repoint, reconcile | The same drill, timed |
| Spend | $150 a month alarm; estimate $98.18 | $400 a month alarm; estimate $213.44 | Budget alerts; `axiom infra cost` |

## 8. Unresolved provider requirements

Each item names who must resolve it.

1. **AWS accounts (operator).** Two accounts: staging and production. Billing is on the operator's
   card or organization. This build created none.
2. **Domain and certificates (operator).** A domain Foldmark controls for `app_domain` and
   `origin_domain`, and DNS validation records for ACM. The viewer certificate is in `us-east-1`,
   as CloudFront requires; the origin certificate is in `ca-central-1`.
3. **Service capabilities to confirm in the target accounts (operator, with AWS documentation).**
   Each needs either a successful plan or apply, or a describe call:
   - the post-quantum ALB policies in `ca-central-1`;
   - `ML_DSA_65` KMS keys in `ca-central-1`;
   - PostgreSQL 17 with `ssl_min_protocol_version = TLSv1.3` on RDS;
   - CloudFront VPC origins for an internal ALB;
   - the managed cache and origin-request policy IDs.
4. **Edge to origin TLS (AWS).** The VPC origin's protocol setting offers TLS 1.2 as its highest
   listed version. No AWS document read in this build says that CloudFront offers TLS 1.3 or
   ML-KEM to origins, so hop 2 is treated as classical (`docs/SECURITY.md`).
5. **GitHub (operator).**
   - Environments `aws-staging` and `aws-production` with required reviewers.
   - Repository variables (step C2).
   - Actions enabled.
   - The first `.terraform.lock.hcl` committed from a trusted `terraform init`.
6. **E-mail delivery (operator, then engineering).** R-ENG-3 needs a sending domain (for example
   SES production access in `ca-central-1`).
7. **Real data and broker access (legal and partners).** Licensed real-time or end-of-day data,
   and any view-only broker aggregator (for example SnapTrade), have their own contracts and
   approvals. They are outside this Terraform.
8. **External probes (operator).** An uptime check outside AWS, and a TLS probe from an ordinary
   network. This build container's HTTPS goes through an intercepting proxy, so it cannot measure
   real endpoints.

## 9. Operator steps

Run every command from a clean checkout. Steps C1 and C2 create billed resources, so do them
only after approval.

**C1. Accounts, state and settings.** Do this for each environment, in its own account:

```bash
terraform -chdir=infra/terraform/bootstrap init
terraform -chdir=infra/terraform/bootstrap plan -var environment=staging -var account_id=<staging id> -out=bootstrap.tfplan
terraform -chdir=infra/terraform/bootstrap apply bootstrap.tfplan     # approval: creates the state bucket and key
```

Then:

1. Put the bucket name and key ARN into `envs/<env>/backend.hcl` and `terraform.tfvars`.
2. Replace every value marked `OPERATOR` in `terraform.tfvars`.
3. Keep the bootstrap's local state file with the operator.

**C2. GitHub release and deploy controls.**

1. Create the environments `aws-staging` and `aws-production`, with required reviewers.
2. Run a first manual apply of the stack from an operator machine. It creates the CI roles:

   ```bash
   terraform -chdir=infra/terraform/stack init -backend-config=../envs/staging/backend.hcl
   terraform -chdir=infra/terraform/stack plan -var-file=../envs/staging/terraform.tfvars -out=tfplan
   terraform -chdir=infra/terraform/stack show -json tfplan > plan.json && uv run axiom infra check --plan plan.json
   terraform -chdir=infra/terraform/stack apply tfplan                  # approval: billed resources
   terraform -chdir=infra/terraform/stack output ci_roles
   ```

3. Set these GitHub variables from the outputs:

   | Variable | Scope | Value |
   |---|---|---|
   | `AWS_PLAN_ROLE_ARN_STAGING`, `AWS_PLAN_ROLE_ARN_PRODUCTION` | Repository | Each account's plan role |
   | `AWS_DEPLOY_ROLE_ARN` | Environment, set separately in `aws-staging` and `aws-production` | That account's deploy role |
   | `AWS_RELEASE_ROLE_ARN`, `IMAGE_SIGNING_KEY_ARN` | Repository | From staging |
   | `ECR_REPOSITORY` | Repository | The staging repository name |
   | `ECR_IMAGE_STAGING`, `ECR_IMAGE_PRODUCTION` | Repository | Each account's repository URL |

4. Commit the release public key to `infra/keys/image-signing.pub` (`infra/keys/README.md`). The
   deploy workflow refuses to run without it.

**C3. CloudFront origin-facing prefix list.** Before the first plan, look up the prefix list and
set `cloudfront_origin_prefix_list_id`:

```bash
aws ec2 describe-managed-prefix-lists --region ca-central-1 \
  --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
  --query 'PrefixLists[0].PrefixListId' --output text
```

**C4. Narrow the load balancer to this account's distributions.** After the first apply has
created the VPC origin, CloudFront has also created a security group in the VPC whose name starts
with `CloudFront-VPCOrigins-Service-SG`. Do not edit that group, and do not create a group with a
name that starts the same way. Set its ID as `vpc_origin_security_group_id`, then plan and apply
again. The ingress rule then references that group instead of the prefix list.

```bash
aws ec2 describe-security-groups --region ca-central-1 \
  --filters Name=vpc-id,Values=<vpc id> Name=group-name,Values='CloudFront-VPCOrigins-Service-SG*' \
  --query 'SecurityGroups[*].[GroupId,GroupName]' --output table
```

**Releasing and deploying** (after C2):

1. **Release (staging account).** Run the `release` workflow on `main`. It builds the image for
   linux/amd64 with provenance and an SBOM, then pushes it by commit SHA. It signs the image with
   the KMS key (`cosign sign --tlog-upload=false`, so nothing goes to the public transparency log),
   verifies the signature and prints the digest.
2. **Deploy.** Run the `deploy` workflow with the environment and the `sha256:` digest. The plan
   job:
   - verifies the signature against `infra/keys/image-signing.pub`;
   - plans with the plan role;
   - runs `axiom infra check --plan`;
   - uploads the plan.

   The apply job waits for the environment's reviewers, then applies that exact saved plan. It
   never runs `-auto-approve`.
3. **Promotion to production (manual, not automated).** Copy the signed image and its signature
   from the staging registry to the production registry, using a production-account session:

   ```bash
   cosign copy <staging ECR>/foldmark@sha256:<digest> <production ECR>/foldmark@sha256:<digest>
   ```

   Then deploy that digest to production. The signature is the staging key's, which the
   committed public key verifies.

**Rolling back** means deploying the previous digest. Record `terraform output running_image`
before every deployment; `docs/RUNBOOK_CUTOVER.md` has the full procedure.

## Sources

The AWS pages below were found by web search on 2026-12-07; their statements are quoted from the
search results, not from a full read in this container. Re-check them before relying on them.

- [AWS Price List bulk API, offer index](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json): fetched directly; the source of every price in section 6
- [Terraform releases](https://releases.hashicorp.com/terraform/) and [terraform-provider-aws releases](https://releases.hashicorp.com/terraform-provider-aws/): fetched directly; the pinned versions
- [CloudFront VPC origins](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html): internal ALBs as origins, the service-managed security group, prefix list or group
- [ALB target groups](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html): targets' certificates are not validated
- [AWS KMS pricing](https://aws.amazon.com/kms/pricing/): key rotation charges (not fetched)
- Post-quantum TLS, KMS ML-DSA and RDS TLS sources: `docs/SECURITY.md`, "Sources checked on 2026-12-07"
