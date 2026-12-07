# One customer-managed KMS key per purpose, so each IAM role is granted only the keys its job
# needs. Key policies delegate to IAM in the owning account (the standard "account root" grant);
# service principals get only the actions and encryption contexts they require.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

locals {
  symmetric = {
    logs     = "CloudWatch Logs groups and the alert topic"
    storage  = "S3 data buckets (raw, research, backups) and the container registry"
    database = "RDS storage, automated snapshots and the managed master-user secret"
    audit    = "audit records (receipts, checkpoints) and the CloudTrail trail"
    tokens   = "envelope key-encryption key for broker tokens: api may encrypt, worker may decrypt"
    secrets  = "Secrets Manager application secrets"
  }
  policies = {
    logs  = data.aws_iam_policy_document.logs.json
    audit = data.aws_iam_policy_document.audit.json
  }
  root = "arn:aws:iam::${var.account_id}:root"
}

data "aws_iam_policy_document" "base" {
  statement {
    sid       = "AccountAdministrationThroughIAM"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = [local.root]
    }
  }
}

data "aws_iam_policy_document" "logs" {
  source_policy_documents = [data.aws_iam_policy_document.base.json]

  statement {
    sid       = "CloudWatchLogsForThisAccount"
    actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = ["arn:aws:logs:${var.region}:${var.account_id}:log-group:*"]
    }
  }

  # CloudWatch alarms and AWS Budgets publish to the KMS-encrypted alert topic.
  statement {
    sid       = "AlarmAndBudgetPublishers"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

data "aws_iam_policy_document" "audit" {
  source_policy_documents = [data.aws_iam_policy_document.base.json]

  statement {
    sid       = "CloudTrailEncryptsThisTrail"
    actions   = ["kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "kms:EncryptionContext:aws:cloudtrail:arn"
      values   = ["arn:aws:cloudtrail:*:${var.account_id}:trail/*"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceArn"
      values   = ["arn:aws:cloudtrail:${var.region}:${var.account_id}:trail/${var.trail_name}"]
    }
  }

  statement {
    sid       = "CloudTrailDescribesKey"
    actions   = ["kms:DescribeKey"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
  }
}

resource "aws_kms_key" "symmetric" {
  for_each                = local.symmetric
  description             = "${var.name} ${each.key}: ${each.value}"
  enable_key_rotation     = true
  rotation_period_in_days = 365
  deletion_window_in_days = 30
  policy                  = lookup(local.policies, each.key, data.aws_iam_policy_document.base.json)
  tags = {
    Purpose = each.key
  }
}

resource "aws_kms_alias" "symmetric" {
  for_each      = local.symmetric
  name          = "alias/${var.name}-${each.key}"
  target_key_id = aws_kms_key.symmetric[each.key].key_id
}

# ML-DSA-65 (FIPS 204) signatures over canonical JSON: decision receipts, ledger checkpoints and
# backup manifests (docs/SECURITY.md). The private key never leaves KMS. Asymmetric keys have no
# automatic rotation: a new key is admitted through a rotation record signed by the current one.
resource "aws_kms_key" "signing" {
  description              = "${var.name} signing: ML-DSA-65 for receipts, ledger checkpoints and backup manifests"
  customer_master_key_spec = "ML_DSA_65"
  key_usage                = "SIGN_VERIFY"
  enable_key_rotation      = false
  deletion_window_in_days  = 30
  policy                   = data.aws_iam_policy_document.base.json
  tags = {
    Purpose = "signing"
  }
}

resource "aws_kms_alias" "signing" {
  name          = "alias/${var.name}-signing"
  target_key_id = aws_kms_key.signing.key_id
}
