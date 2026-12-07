#!/usr/bin/env bash
# Infrastructure checks, in order of what needs the least:
#   1. axiom infra check     - this repository's policy checker; no Terraform, no network
#   2. terraform fmt -check  - Terraform only
#   3. offline dry plans     - Terraform plus registry.terraform.io (no AWS account)
#   4. checkov               - pinned checkov from PyPI
# The CI workflow (infrastructure job) runs this on every pull request; docs/CLOUD.md records
# which steps ran where.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
uv run axiom infra check
terraform fmt -check -recursive -diff infra/terraform
infra/scripts/plan_offline.sh staging
infra/scripts/plan_offline.sh production
uvx --from "checkov==${CHECKOV_VERSION:-3.4.14}" checkov -d infra/terraform --framework terraform \
  --quiet --compact --skip-path infra/terraform/dryrun
