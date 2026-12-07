# One Foldmark environment in one AWS account, in ca-central-1. See docs/CLOUD.md for the
# architecture, costs, targets and the operator steps; nothing here is applied by this build.

locals {
  name      = "foldmark-${var.environment}"
  trail_arn = "arn:aws:cloudtrail:${var.region}:${var.account_id}:trail/${local.name}"
  buckets = {
    for purpose in ["raw", "research", "backups", "audit", "logs", "edge-logs", "trail"] :
    purpose => "foldmark-${var.environment}-${purpose}-${var.account_id}"
  }
}

# The Elastic Load Balancing log-delivery account for this Region (a static table in the
# provider: no API call).
data "aws_elb_service_account" "this" {}

module "keys" {
  source     = "../modules/keys"
  name       = local.name
  account_id = var.account_id
  region     = var.region
  trail_name = local.name
}

module "network" {
  source             = "../modules/network"
  name               = local.name
  environment        = var.environment
  account_id         = var.account_id
  region             = var.region
  cidr               = var.vpc_cidr
  azs                = var.azs
  nat_gateway_count  = var.nat_gateway_count
  enable_flow_logs   = var.enable_flow_logs
  log_retention_days = var.log_retention_days
  logs_kms_key_arn   = module.keys.arns["logs"]
}

# --- buckets: one purpose each ---------------------------------------------------------------

module "raw_bucket" {
  source      = "../modules/bucket"
  name        = local.buckets["raw"]
  purpose     = "licensed raw market data as received; retention set by the licence"
  data_class  = "licensed-raw"
  kms_key_arn = module.keys.arns["storage"]
  expire_days = var.raw_retention_days
}

module "research_bucket" {
  source      = "../modules/bucket"
  name        = local.buckets["research"]
  purpose     = "Parquet snapshots, model artifacts and experiment records"
  data_class  = "derived"
  kms_key_arn = module.keys.arns["storage"]
  expire_days = 0
}

module "backups_bucket" {
  source      = "../modules/bucket"
  name        = local.buckets["backups"]
  purpose     = "signed backups (axiom ops backup) and restore drill evidence"
  data_class  = "backup"
  kms_key_arn = module.keys.arns["storage"]
  expire_days = var.backups_retention_days
}

module "audit_bucket" {
  source                 = "../modules/bucket"
  name                   = local.buckets["audit"]
  purpose                = "decision receipts and signed ledger checkpoints"
  data_class             = "audit"
  kms_key_arn            = module.keys.arns["audit"]
  expire_days            = 0
  noncurrent_expire_days = 365
  object_lock = {
    enabled = var.audit_object_lock.enabled
    mode    = var.audit_object_lock.mode
    days    = var.audit_object_lock.days
  }
}

data "aws_iam_policy_document" "alb_logs" {
  statement {
    sid       = "ElasticLoadBalancingLogDelivery"
    actions   = ["s3:PutObject"]
    resources = ["arn:aws:s3:::${local.buckets["logs"]}/alb/AWSLogs/${var.account_id}/*"]
    principals {
      type        = "AWS"
      identifiers = [data.aws_elb_service_account.this.arn]
    }
  }
}

# Load balancer access logs: Elastic Load Balancing writes only to SSE-S3 buckets.
module "logs_bucket" {
  source            = "../modules/bucket"
  name              = local.buckets["logs"]
  purpose           = "load balancer access logs (no query strings carry secrets: src/axiom/api/logs.py)"
  data_class        = "operations"
  kms_key_arn       = ""
  expire_days       = var.access_log_retention_days
  extra_policy_json = data.aws_iam_policy_document.alb_logs.json
}

# CloudFront standard logging needs a bucket with ACLs enabled; cookies are not logged.
module "edge_logs_bucket" {
  source      = "../modules/bucket"
  name        = local.buckets["edge-logs"]
  purpose     = "CloudFront access logs"
  data_class  = "operations"
  kms_key_arn = ""
  expire_days = var.access_log_retention_days
  acl_enabled = true
}

data "aws_iam_policy_document" "trail" {
  statement {
    sid       = "CloudTrailAclCheck"
    actions   = ["s3:GetBucketAcl"]
    resources = ["arn:aws:s3:::${local.buckets["trail"]}"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceArn"
      values   = [local.trail_arn]
    }
  }
  statement {
    sid       = "CloudTrailWrite"
    actions   = ["s3:PutObject"]
    resources = ["arn:aws:s3:::${local.buckets["trail"]}/AWSLogs/${var.account_id}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "s3:x-amz-acl"
      values   = ["bucket-owner-full-control"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceArn"
      values   = [local.trail_arn]
    }
  }
}

module "trail_bucket" {
  source            = "../modules/bucket"
  name              = local.buckets["trail"]
  purpose           = "CloudTrail logs (log file validation on)"
  data_class        = "audit"
  kms_key_arn       = module.keys.arns["audit"]
  expire_days       = var.trail_retention_days
  extra_policy_json = data.aws_iam_policy_document.trail.json
}

# --- certificates, service, database, edge ---------------------------------------------------

module "certificates" {
  source = "../modules/certificates"
  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }
  app_domain      = var.app_domain
  origin_domain   = var.origin_domain
  route53_zone_id = var.route53_zone_id
}

module "service" {
  source                           = "../modules/service"
  name                             = local.name
  environment                      = var.environment
  region                           = var.region
  account_id                       = var.account_id
  vpc_id                           = module.network.vpc_id
  vpc_cidr                         = module.network.vpc_cidr
  app_subnet_ids                   = module.network.app_subnet_ids
  app_mode                         = var.app_mode
  image_digest                     = var.image_digest
  shared_store_ready               = var.shared_store_ready
  cpu_architecture                 = var.cpu_architecture
  app_cpu                          = var.app_cpu
  app_memory                       = var.app_memory
  app_desired_count                = var.app_desired_count
  worker_cpu                       = var.worker_cpu
  worker_memory                    = var.worker_memory
  worker_desired_count             = var.worker_desired_count
  research_schedule_enabled        = var.research_schedule_enabled
  research_schedule                = var.research_schedule
  research_command                 = var.research_command
  research_cpu                     = var.research_cpu
  research_memory                  = var.research_memory
  log_retention_days               = var.log_retention_days
  container_insights               = var.container_insights
  logs_kms_key_arn                 = module.keys.arns["logs"]
  storage_kms_key_arn              = module.keys.arns["storage"]
  audit_kms_key_arn                = module.keys.arns["audit"]
  tokens_kms_key_arn               = module.keys.arns["tokens"]
  secrets_kms_key_arn              = module.keys.arns["secrets"]
  signing_key_arn                  = module.keys.signing_key_arn
  raw_bucket_arn                   = module.raw_bucket.arn
  research_bucket_arn              = module.research_bucket.arn
  backups_bucket_arn               = module.backups_bucket.arn
  audit_bucket_arn                 = module.audit_bucket.arn
  logs_bucket_name                 = module.logs_bucket.name
  db_resource_id                   = var.enable_database ? module.database[0].resource_id : ""
  origin_certificate_arn           = module.certificates.origin_certificate_arn
  alb_ssl_policy                   = var.alb_ssl_policy
  alb_deletion_protection          = var.deletion_protection
  cloudfront_origin_prefix_list_id = var.cloudfront_origin_prefix_list_id
  vpc_origin_security_group_id     = var.vpc_origin_security_group_id
  app_secrets                      = var.app_secrets
}

module "database" {
  source                 = "../modules/database"
  count                  = var.enable_database ? 1 : 0
  name                   = local.name
  vpc_id                 = module.network.vpc_id
  subnet_ids             = module.network.data_subnet_ids
  client_security_groups = module.service.client_security_groups
  kms_key_arn            = module.keys.arns["database"]
  logs_kms_key_arn       = module.keys.arns["logs"]
  instance_class         = var.db_instance_class
  multi_az               = var.db_multi_az
  backup_retention_days  = var.db_backup_retention_days
  deletion_protection    = var.deletion_protection
  log_retention_days     = var.log_retention_days
}

module "edge" {
  source = "../modules/edge"
  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }
  name                         = local.name
  app_domain                   = var.app_domain
  origin_domain                = var.origin_domain
  route53_zone_id              = var.route53_zone_id
  alb_arn                      = module.service.alb_arn
  alb_dns_name                 = module.service.alb_dns_name
  alb_zone_id                  = module.service.alb_zone_id
  viewer_certificate_arn       = module.certificates.viewer_certificate_arn
  viewer_min_tls               = var.viewer_min_tls
  price_class                  = var.price_class
  edge_logs_bucket_domain_name = module.edge_logs_bucket.domain_name
  enable_waf                   = var.enable_waf
  waf_rate_limit               = var.waf_rate_limit
  csp_enforce                  = var.csp_enforce
}

# --- operations and CI -------------------------------------------------------------------------

module "operations" {
  source                  = "../modules/operations"
  name                    = local.name
  account_id              = var.account_id
  trail_bucket_name       = module.trail_bucket.name
  audit_bucket_arn        = module.audit_bucket.arn
  audit_kms_key_arn       = module.keys.arns["audit"]
  logs_kms_key_arn        = module.keys.arns["logs"]
  alert_emails            = var.alert_emails
  alb_arn_suffix          = module.service.alb_arn_suffix
  target_group_arn_suffix = module.service.target_group_arn_suffix
  app_log_group_name      = module.service.app_log_group_name
  db_identifier           = var.enable_database ? local.name : ""
  p95_latency_seconds     = var.p95_latency_seconds
  max_5xx_per_5min        = var.max_5xx_per_5min
  monthly_budget_usd      = var.monthly_budget_usd
}

module "ci" {
  source                     = "../modules/ci"
  name                       = local.name
  github_repository          = var.github_repository
  github_environment         = var.github_environment
  create_oidc_provider       = var.create_oidc_provider
  existing_oidc_provider_arn = var.existing_oidc_provider_arn
  state_bucket_name          = var.state_bucket_name
  state_kms_key_arn          = var.state_kms_key_arn
  ecr_repository_arn         = module.service.ecr_repository_arn
  storage_kms_key_arn        = module.keys.arns["storage"]
  enable_release             = var.enable_release
}
