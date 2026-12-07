# terraform -chdir=infra/terraform/stack init -backend-config=../envs/staging/backend.hcl
# Values come from the bootstrap outputs for the staging account (OPERATOR).
bucket     = "foldmark-staging-tfstate-000000000000"
key        = "foldmark/staging.tfstate"
region     = "ca-central-1"
kms_key_id = "arn:aws:kms:ca-central-1:000000000000:key/00000000-0000-0000-0000-000000000000"
