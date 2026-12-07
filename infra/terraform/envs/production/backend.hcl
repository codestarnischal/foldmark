# terraform -chdir=infra/terraform/stack init -backend-config=../envs/production/backend.hcl
# Values come from the bootstrap outputs for the production account (OPERATOR).
bucket     = "foldmark-production-tfstate-000000000000"
key        = "foldmark/production.tfstate"
region     = "ca-central-1"
kms_key_id = "arn:aws:kms:ca-central-1:000000000000:key/00000000-0000-0000-0000-000000000000"
