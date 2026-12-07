# Runbook: cutover to AWS, rollback, restore and migration reconciliation

**Status: not executed.** Nothing here has run against AWS. Render serves the public demo and stays
the demo until an operator authorizes Cutover A below. Each cutover is a separate decision with
its own recorded approval:

| Cutover | What changes | Can it run with this build? |
|---|---|---|
| **A. Demo hosting** | The SYNTHETIC demo also runs in AWS staging (`app_mode = "demo"`), so the real network hops can be measured. Render keeps serving it during the soak | Yes, after the approvals and steps C1–C4 in `docs/CLOUD.md` |
| **B. Pilot launch** | Production (`app_mode = "pilot"`) opens to pilot users | **No.** The build refuses any environment other than `demo`. It also needs R-ENG-1 to R-ENG-3 (`docs/CLOUD.md` section 2), and the legal, privacy and partner approvals in `CLAUDE.md`. Nothing in either cutover enables live trading |

## 1. Rules that hold through every step

- **Demo records are never real.**
  - Everything the demo holds is SYNTHETIC or simulated: Render's store, the AWS staging task's
    SQLite files and any backup of either. Its ledgers are `DEMO` or `PRACTICE` mode; live
    execution is not representable.
  - None of it is imported into production, counted as a user, a balance or a result, or used to
    test a migration's totals as if it were real.
  - Production starts empty.
- **Deploy by digest only.** A deployment names an image `sha256:` digest that the release
  workflow signed. Tags are never deployed.
- **Record the rollback target before every deployment.** Run
  `terraform -chdir=infra/terraform/stack output running_image` and record its output.
- **Approvals.** Paid resources, DNS changes and the production apply each need an operator
  approval, recorded with who approved it, when and the plan digest. The GitHub environment
  reviewers approve applies; they are not a substitute for the operator's decision to cut over.

## 2. Before Cutover A

1. **CI green on the change.**
   - The `verify` job: `scripts/verify.sh`.
   - The `infrastructure` job: `infra/scripts/lint.sh`, which runs `terraform fmt`, `validate`,
     the offline dry plans of both environments and checkov.

   These were **not run** in the build that wrote this runbook; the first CI run is their first
   execution. Treat any failure as a blocker, not a warning.
2. **Steps C1–C4 complete for staging** (`docs/CLOUD.md` section 9). This includes the committed
   `infra/keys/image-signing.pub`.
3. **Plan reviewed.** Review the staging `terraform plan` and its `axiom infra check --plan` result,
   both artifacts of the deploy workflow. The plan contains no `aws_db_instance` (staging has no
   database), the load balancer is internal, and the estimated cost is under the budget:

   ```bash
   uv run axiom infra cost --env staging   # exits 1 above monthly_budget_usd
   ```
4. **Alert path tested.** Confirm the SNS e-mail subscription for each address in `alert_emails`,
   then set an alarm to ALARM once:

   ```bash
   aws cloudwatch set-alarm-state --region ca-central-1 --alarm-name foldmark-staging-app-errors \
     --state-value ALARM --state-reason "cutover alert test"
   ```

   (Take the alarm's name from the AWS console if the prefix differs.)
5. **DNS prepared.** Lower the TTL of the record that will change to 60 s at least one old-TTL
   period before the change. This applies only if Cutover A changes a public name at all; a new
   staging name needs no TTL change.

## 3. Cutover A: steps

1. Run the `release` workflow on `main`, and record the digest it prints.
2. Run the `deploy` workflow with `environment = staging` and that digest:

   ```bash
   gh workflow run deploy.yml -f environment=staging -f image_digest=sha256:<digest>
   ```

   Review the plan job's artifacts (`tfplan`, `plan.json`, `check.json`), then approve the
   `aws-staging` environment.
3. Wait until the service is steady:

   ```bash
   aws ecs describe-services --region ca-central-1 --cluster <ecs_cluster> --services <ecs_app_service> \
     --query 'services[0].deployments[*].[status,rolloutState,runningCount,desiredCount]' --output table
   ```

   A single `PRIMARY` row with `COMPLETED` means the deployment finished. A `FAILED` row means the
   circuit breaker rolled back (section 4).
4. Run the checks in `docs/CLOUD.md` section 4 from an ordinary network:
   - cache headers;
   - no direct origin access;
   - `axiom security probe` (record the TLS version and group in `docs/SECURITY.md`, hops 1 and 3);
   - a log read for cookies, tokens and e-mail addresses.
5. Walk the demo flow once on the AWS URL: sign in with the demo mailbox, use the sample
   portfolio, approve a Practice rule, see a simulated fill, read the no-trade explanation. The
   banner must say SYNTHETIC and demo.
6. **Soak for 7 days.** The cutover holds when, during the soak:
   - no alarm fired that was not explained;
   - the budget forecast stayed under 100 %;
   - no secret or e-mail address was found in any log.

   Render keeps serving throughout.
7. **The operator decides** whether the public demo link moves to AWS and when Render is retired.
   It is a separate approval. Retiring Render deletes no real data, because it holds none.

## 4. Rollback

| Situation | Action |
|---|---|
| A deployment fails its health checks | ECS's circuit breaker rolls back to the previous task definition by itself. Confirm with the `describe-services` command above, then fix forward or redeploy the recorded digest |
| A deployment is healthy but wrong | Redeploy the recorded previous digest with the `deploy` workflow (same commands as section 3, with the old digest). In demo mode the redeploy resets the SYNTHETIC data, which is expected |
| An infrastructure change is wrong | Revert the commit on a branch and open a pull request. Then plan, review and apply through the `deploy` workflow. Never run `terraform destroy` on production; the database has deletion protection and a final snapshot |
| The public name was moved and must go back | Point the record back to Render (its TTL was lowered in step 2.5). Render was not changed, so nothing else is needed |
| A security incident | Open an incident shutdown, which blocks new submissions and keeps read-only views: `uv run axiom ops incident open --data-dir <dir> --reason "<why>" --actor <name>` locally. In AWS, scale the service to 0 tasks with an approved apply (`app_desired_count = 0`), then follow `docs/SECURITY.md` |

## 5. Terraform import (resources that already exist)

The stack creates everything it manages. These existing resources may need adopting:

- **The GitHub OIDC provider.** An account has at most one per URL. If one exists, set
  `create_oidc_provider = false` and `existing_oidc_provider_arn = <arn>` rather than importing it,
  so this stack never owns or deletes a provider other stacks use.
- **A Route 53 hosted zone.** Zones are referenced by `route53_zone_id`, never created.
- **Anything created by hand during an incident.** Adopt it with an `import` block on a branch,
  plan it (the plan must show `import`, no `destroy`), review and apply:

  ```hcl
  import {
    to = module.edge.aws_route53_record.app["A"]
    id = "<zone id>_<name>_A"
  }
  ```

  Delete the block after the apply.

## 6. Restore drill (tested restore)

**Observed in this build (local, SYNTHETIC):** `uv run axiom ops restore-drill` passes 7 steps:

1. It writes an online backup with an ML-DSA-65-signed manifest.
2. It restores the backup into a new directory, with the same cash, holdings and receipts, and the
   start-up check passes.
3. It refuses to restore into a non-empty target.
4. It refuses an altered backup file.
5. It refuses a manifest edited to match the alteration.
6. It refuses a manifest re-signed by an unknown key.
7. It refuses an altered ledger at start-up, because the hash chain is broken.

**Staging (after Cutover A).** The demo has no database. The drill covers the signed backup path in
the task:

1. Take a backup (`axiom ops backup --data-dir ... --out ... --signing-key ...`) and copy it to the
   backups bucket.
2. Restore it with `axiom ops restore --backup ... --data-dir <new dir> --registry ... --pinned-root
   ...` on an operator machine.
3. Run `axiom replay --db <restored ledger>`. It verifies the hash chain and replays every account;
   cash and holdings must equal the pre-backup values.

**Production pilot (pending R-ENG-1).** Before the pilot opens, and quarterly after that, restore
to a new instance and never over the live one:

```bash
aws rds restore-db-instance-to-point-in-time --region ca-central-1 \
  --source-db-instance-identifier foldmark-production \
  --target-db-instance-identifier foldmark-production-drill-<yyyymmdd> \
  --use-latest-restorable-time --db-instance-class db.t4g.small --no-multi-az \
  --db-subnet-group-name <the stack's subnet group> --vpc-security-group-ids <database group> \
  --no-publicly-accessible --enable-iam-database-authentication --deletion-protection
```

Then:

1. Reconcile the drill instance as in section 7.
2. Time the whole drill against the draft RTO of 4 hours and the RPO of 15 minutes.
3. Remove the drill instance's deletion protection and delete it with an approved command.

Record the timings and the reconciliation result in `docs/BUILD_STATUS.md`.

## 7. Migration reconciliation

There is nothing to migrate for Cutover A: the AWS demo starts fresh and Render's records stay on
Render.

For the pilot, the SQLite to PostgreSQL move (R-ENG-1) moves only real pilot records. A migration
run is accepted only when all of the following hold:

1. **Scope.** The source contains no `DEMO`-mode ledger, no SYNTHETIC dataset and no demo tenant.
   The migration refuses such records; it does not filter them silently. Each refusal is listed by
   identifier and reason.
2. **Counts.** Per table, the source and target counts match: accounts, consents and rule versions,
   orders, fills, cash movements, decisions, receipts, reconciliation events.
3. **Ledger.** For every account, `axiom replay` on the source and an equivalent replay on the target
   give the same cash and holdings to the cent. The hash chain verifies on both, and the last
   checkpoint's ML-DSA signature verifies on the target.
4. **Receipts.** Every decision receipt's signature verifies after the move; content digests are
   unchanged.
5. **Idempotency.** Running the migration a second time changes nothing (zero rows written).
6. **Order state.** No order is in an unknown state. Any order that is not final is reconciled
   with its source of truth before cutover, never retried blindly.

If any check fails, the cutover stops and the source stays authoritative. A failed run is
discarded, not patched by hand.
