terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
  }

  # bucket, key, region and kms_key_id come from envs/<environment>/backend.hcl:
  #   terraform -chdir=infra/terraform/stack init -backend-config=../envs/staging/backend.hcl
  # One state per account; S3 native locking (no DynamoDB table).
  backend "s3" {
    use_lockfile = true
    encrypt      = true
  }
}
