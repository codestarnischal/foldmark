# Run once per AWS account, with local state, before the stack: the encrypted, versioned bucket
# that holds the stack's Terraform state (S3 native locking).
#
#   terraform -chdir=infra/terraform/bootstrap init
#   terraform -chdir=infra/terraform/bootstrap plan -var environment=staging -var account_id=<id>
#
# Keep the bootstrap's own terraform.tfstate with the operator (it names only these resources).

terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
  }
}

variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment is staging or production."
  }
}

variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id is a 12-digit AWS account number."
  }
}

provider "aws" {
  region              = "ca-central-1"
  allowed_account_ids = [var.account_id]

  default_tags {
    tags = {
      Project     = "foldmark"
      Environment = var.environment
      ManagedBy   = "terraform-bootstrap"
    }
  }
}

resource "aws_kms_key" "state" {
  description             = "foldmark-${var.environment} Terraform state"
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "state" {
  name          = "alias/foldmark-${var.environment}-tfstate"
  target_key_id = aws_kms_key.state.key_id
}

module "state_bucket" {
  source                 = "../modules/bucket"
  name                   = "foldmark-${var.environment}-tfstate-${var.account_id}"
  purpose                = "Terraform state for the foldmark-${var.environment} stack"
  data_class             = "operations"
  kms_key_arn            = aws_kms_key.state.arn
  expire_days            = 0
  noncurrent_expire_days = 90
}

output "state_bucket_name" {
  value = module.state_bucket.name
}

output "state_kms_key_arn" {
  value = aws_kms_key.state.arn
}
