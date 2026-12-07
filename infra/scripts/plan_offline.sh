#!/usr/bin/env bash
# Offline dry plan of one environment: no AWS account, no credentials, no AWS API call.
# Needs Terraform >= 1.10 and access to registry.terraform.io (provider download).
#
#   infra/scripts/plan_offline.sh staging      # or production
#
# Writes artifacts/iac/<env>/plan.json and checks it with `axiom infra check --plan`.
# Not run in the build that wrote it: that environment refused to execute Terraform.
set -euo pipefail
env="${1:?usage: plan_offline.sh staging|production}"
case "$env" in staging|production) ;; *) echo "unknown environment: $env" >&2; exit 2 ;; esac
root="$(cd "$(dirname "$0")/../.." && pwd)"
out="$root/artifacts/iac/$env"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp -R "$root/infra/terraform" "$work/terraform"
cp "$work/terraform/dryrun/aws_override.tf" "$work/terraform/stack/aws_override.tf"
tf() { terraform -chdir="$work/terraform/stack" "$@"; }

tf init -input=false -no-color >/dev/null
tf validate -no-color
tf plan -input=false -no-color -refresh=false -lock=false \
  -var-file="../envs/$env/terraform.tfvars" -out=dryrun.tfplan >"$work/plan.txt"
mkdir -p "$out"
tf show -json dryrun.tfplan >"$out/plan.json"
grep -E '^Plan:' "$work/plan.txt" | tee "$out/summary.txt"
(cd "$root" && uv run axiom infra check --plan "$out/plan.json" --json "$out/check.json")
