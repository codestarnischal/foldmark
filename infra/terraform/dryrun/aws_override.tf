# Offline dry plan: copied next to the stack by infra/scripts/plan_offline.sh, never committed
# beside it. It swaps the S3 backend for local state and gives the AWS provider placeholder
# credentials with every account check skipped, so `terraform plan` can build the full plan of
# a first apply without any AWS account or network call to AWS. It proves the configuration
# evaluates; it does not prove AWS would accept it (quotas, names, Region support).

terraform {
  backend "local" {
    path = "dryrun.tfstate"
  }
}

provider "aws" {
  access_key                  = "dry-run-placeholder"
  secret_key                  = "dry-run-placeholder"
  allowed_account_ids         = null
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
  skip_region_validation      = true
}

provider "aws" {
  alias                       = "us_east_1"
  access_key                  = "dry-run-placeholder"
  secret_key                  = "dry-run-placeholder"
  allowed_account_ids         = null
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
  skip_region_validation      = true
}
