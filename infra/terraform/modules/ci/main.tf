# GitHub Actions identity federation: no long-lived AWS keys in CI. Three roles:
#   plan    - read-only; any branch or pull request of the repository may plan.
#   release - pushes images to this account's registry and signs them; main branch only.
#   deploy  - applies a reviewed plan; only jobs bound to the protected GitHub environment
#             (required reviewers, set by the operator in GitHub) can assume it.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

locals {
  oidc_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : var.existing_oidc_provider_arn
  issuer   = "token.actions.githubusercontent.com"
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = "https://${local.issuer}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "trust" {
  for_each = {
    plan    = ["repo:${var.github_repository}:*"]
    release = ["repo:${var.github_repository}:ref:refs/heads/main"]
    deploy  = ["repo:${var.github_repository}:environment:${var.github_environment}"]
  }
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.issuer}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "${local.issuer}:sub"
      values   = each.value
    }
  }
}

resource "aws_iam_role" "plan" {
  name                 = "${var.name}-ci-plan"
  assume_role_policy   = data.aws_iam_policy_document.trust["plan"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "plan_read_only" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

data "aws_iam_policy_document" "state_read" {
  statement {
    sid       = "ReadState"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = ["arn:aws:s3:::${var.state_bucket_name}", "arn:aws:s3:::${var.state_bucket_name}/*"]
  }
  statement {
    sid       = "StateKey"
    actions   = ["kms:Decrypt"]
    resources = [var.state_kms_key_arn]
  }
}

resource "aws_iam_role_policy" "plan_state" {
  name   = "read-terraform-state"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.state_read.json
}

# ReadOnlyAccess also reads object contents, log events and stored values. A plan needs none of
# them (it reads configuration, not data), and any branch of the repository may assume this
# role, so they are denied outright. The state objects stay readable, and so do container
# images (our own code), which the deploy workflow pulls to verify their signatures.
data "aws_iam_policy_document" "plan_no_data" {
  statement {
    sid           = "NoObjectContentsOutsideState"
    effect        = "Deny"
    actions       = ["s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectAttributes", "s3:GetObjectTorrent"]
    not_resources = ["arn:aws:s3:::${var.state_bucket_name}/*"]
  }
  statement {
    sid    = "NoLogContents"
    effect = "Deny"
    actions = [
      "logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery", "logs:GetQueryResults",
      "logs:StartLiveTail", "logs:GetLogRecord", "logs:Unmask",
      "wafv2:GetSampledRequests", # request samples carry headers, Authorization included
    ]
    resources = ["*"]
  }
  statement {
    sid    = "NoStoredValues"
    effect = "Deny"
    actions = [
      "secretsmanager:GetSecretValue", "ssm:GetParameter", "ssm:GetParameters",
      "ssm:GetParametersByPath", "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query",
      "dynamodb:Scan",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "plan_no_data" {
  name   = "no-data-reads"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan_no_data.json
}

# Image signing key for cosign (ECDSA P-256 in KMS; the private key never leaves KMS).
resource "aws_kms_key" "image_signing" {
  count                    = var.enable_release ? 1 : 0
  description              = "${var.name} release: container image signatures (cosign)"
  customer_master_key_spec = "ECC_NIST_P256"
  key_usage                = "SIGN_VERIFY"
  enable_key_rotation      = false
  deletion_window_in_days  = 30
  tags = {
    Purpose = "image-signing"
  }
}

resource "aws_kms_alias" "image_signing" {
  count         = var.enable_release ? 1 : 0
  name          = "alias/${var.name}-image-signing"
  target_key_id = aws_kms_key.image_signing[0].key_id
}

resource "aws_iam_role" "release" {
  count                = var.enable_release ? 1 : 0
  name                 = "${var.name}-ci-release"
  assume_role_policy   = data.aws_iam_policy_document.trust["release"].json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "release" {
  statement {
    sid       = "RegistryTokenIsAccountWide"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "PushThisRepositoryOnly"
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:GetDownloadUrlForLayer", "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart",
    ]
    resources = [var.ecr_repository_arn]
  }
  statement {
    sid       = "RegistryKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.storage_kms_key_arn]
  }
  dynamic "statement" {
    for_each = var.enable_release ? [1] : []
    content {
      sid       = "SignImages"
      actions   = ["kms:Sign", "kms:GetPublicKey", "kms:DescribeKey"]
      resources = [aws_kms_key.image_signing[0].arn]
    }
  }
}

resource "aws_iam_role_policy" "release" {
  count  = var.enable_release ? 1 : 0
  name   = "push-and-sign"
  role   = aws_iam_role.release[0].id
  policy = data.aws_iam_policy_document.release.json
}

# Terraform manages networks, keys, roles and databases, so the deploy role is broad. It is
# reachable only from the protected GitHub environment (required reviewers), every call is in
# CloudTrail, and production is a separate account (docs/CLOUD.md).
resource "aws_iam_role" "deploy" {
  name                 = "${var.name}-ci-deploy"
  assume_role_policy   = data.aws_iam_policy_document.trust["deploy"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "deploy_admin" {
  #checkov:skip=CKV_AWS_274:Terraform apply needs broad rights; reachable only from the reviewed GitHub environment
  role       = aws_iam_role.deploy.name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}
