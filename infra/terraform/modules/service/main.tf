# Container registry, ECS Fargate cluster, the app/worker/research task definitions with separate
# IAM roles, the internal load balancer (post-quantum hybrid TLS policy) and the research schedule.
#
# Two run modes (docs/CLOUD.md):
#   demo  - the current build: one task runs `axiom serve` with the in-process worker, SYNTHETIC
#           data, demo sign-in and SQLite on the task's own storage (lost on every deployment).
#           The same thing Render runs today, hosted in ca-central-1 to measure the real hops.
#   pilot - the hosted pilot. The current build refuses to start outside environment=demo, so a
#           pilot task fails closed until R-ENG-1..3 are delivered (PostgreSQL store, worker
#           process, e-mail delivery). More than one app task or a separate worker needs
#           shared_store_ready = true, which the stack refuses until then.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

locals {
  demo    = var.app_mode == "demo"
  pilot   = var.app_mode == "pilot"
  running = var.image_digest != ""
  repo    = aws_ecr_repository.app.repository_url
  image   = local.running ? "${local.repo}@${var.image_digest}" : "${local.repo}:unbuilt"
  port    = 8443

  base_environment = [
    { name = "FOLDMARK_ENV", value = local.demo ? "demo" : var.environment },
    { name = "FOLDMARK_PUBLIC_DEMO", value = local.demo ? "1" : "0" },
    { name = "FOLDMARK_MAILBOX", value = local.demo ? "local" : "none" },
    { name = "FOLDMARK_DATA_DIR", value = "/data" },
    { name = "FOLDMARK_LOG_FORMAT", value = "json" },
    { name = "FOLDMARK_LLM_PROVIDER", value = "off" },
  ]
  secrets = [for name, arn in var.app_secrets : { name = name, valueFrom = arn }]

  log_configuration = {
    for role in ["app", "worker", "research"] : role => {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.task[role].name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = role
        "mode"                  = "non-blocking"
        "max-buffer-size"       = "4m"
      }
    }
  }
  linux_parameters = {
    initProcessEnabled = true
    capabilities       = { drop = ["ALL"] }
  }
  task_family_arn = "arn:aws:ecs:${var.region}:${var.account_id}:task-definition"
}

# --- registry ------------------------------------------------------------------------------

resource "aws_ecr_repository" "app" {
  name                 = var.name
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = var.storage_kms_key_arn
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the newest 50 images: every one is a rollback target"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 50
      }
      action = { type = "expire" }
    }]
  })
}

# --- logs and cluster ----------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "task" {
  for_each          = toset(["app", "worker", "research"])
  name              = "/foldmark/${var.environment}/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.logs_kms_key_arn
}

resource "aws_ecs_cluster" "this" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = var.container_insights
  }
}

resource "aws_ecs_cluster_capacity_providers" "this" {
  cluster_name       = aws_ecs_cluster.this.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
  }
}

# --- IAM: one execution role, one task role per job ------------------------------------------

data "aws_iam_policy_document" "tasks_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:ecs:${var.region}:${var.account_id}:*"]
    }
  }
}

data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "RegistryTokenIsAccountWide"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid       = "PullThisRepositoryOnly"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [aws_ecr_repository.app.arn]
  }
  statement {
    sid       = "RegistryKey"
    actions   = ["kms:Decrypt"]
    resources = [var.storage_kms_key_arn]
  }
  statement {
    sid       = "WriteTaskLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [for group in aws_cloudwatch_log_group.task : "${group.arn}:*"]
  }
  dynamic "statement" {
    for_each = length(var.app_secrets) == 0 ? [] : [1]
    content {
      sid       = "ReadNamedSecretsOnly"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = values(var.app_secrets)
    }
  }
  dynamic "statement" {
    for_each = length(var.app_secrets) == 0 ? [] : [1]
    content {
      sid       = "SecretsKey"
      actions   = ["kms:Decrypt"]
      resources = [var.secrets_kms_key_arn]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${var.name}-task-execution"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

resource "aws_iam_role_policy" "execution" {
  name   = "pull-image-write-logs"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}

# API: append audit records, wrap (never unwrap) broker tokens, verify signatures.
data "aws_iam_policy_document" "api" {
  statement {
    sid       = "AppendAuditRecords"
    actions   = ["s3:PutObject", "s3:GetObject"]
    resources = ["${var.audit_bucket_arn}/receipts/*", "${var.audit_bucket_arn}/checkpoints/*"]
  }
  statement {
    sid       = "AuditKey"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [var.audit_kms_key_arn]
  }
  statement {
    sid       = "WrapBrokerTokensOnly"
    actions   = ["kms:GenerateDataKey", "kms:Encrypt"]
    resources = [var.tokens_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:EncryptionContext:environment"
      values   = [var.environment]
    }
  }
  statement {
    sid       = "VerifySignatures"
    actions   = ["kms:GetPublicKey", "kms:Verify"]
    resources = [var.signing_key_arn]
  }
  dynamic "statement" {
    for_each = var.db_resource_id == "" ? [] : [1]
    content {
      sid       = "DatabaseAsApiUser"
      actions   = ["rds-db:connect"]
      resources = ["arn:aws:rds-db:${var.region}:${var.account_id}:dbuser:${var.db_resource_id}/foldmark_api"]
    }
  }
}

# Worker (the broker boundary): unwrap broker tokens, sign checkpoints and backup manifests.
data "aws_iam_policy_document" "worker" {
  statement {
    sid       = "UnwrapBrokerTokens"
    actions   = ["kms:Decrypt"]
    resources = [var.tokens_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:EncryptionContext:environment"
      values   = [var.environment]
    }
  }
  statement {
    sid       = "SignCheckpointsAndManifests"
    actions   = ["kms:Sign", "kms:GetPublicKey"]
    resources = [var.signing_key_arn]
  }
  statement {
    sid       = "WriteBackupsAndCheckpoints"
    actions   = ["s3:PutObject", "s3:GetObject"]
    resources = ["${var.backups_bucket_arn}/*", "${var.audit_bucket_arn}/checkpoints/*"]
  }
  statement {
    sid       = "ListBackups"
    actions   = ["s3:ListBucket"]
    resources = [var.backups_bucket_arn]
  }
  statement {
    sid       = "BucketKeys"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [var.storage_kms_key_arn, var.audit_kms_key_arn]
  }
  dynamic "statement" {
    for_each = var.db_resource_id == "" ? [] : [1]
    content {
      sid       = "DatabaseAsWorkerUser"
      actions   = ["rds-db:connect"]
      resources = ["arn:aws:rds-db:${var.region}:${var.account_id}:dbuser:${var.db_resource_id}/foldmark_worker"]
    }
  }
}

# Research: read licensed raw data, read and write research snapshots. No account data, no
# tokens, no signing key, no database.
data "aws_iam_policy_document" "research" {
  statement {
    sid       = "ReadLicensedRaw"
    actions   = ["s3:GetObject"]
    resources = ["${var.raw_bucket_arn}/*"]
  }
  statement {
    sid       = "ReadWriteResearch"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${var.research_bucket_arn}/*"]
  }
  statement {
    sid       = "ListDataBuckets"
    actions   = ["s3:ListBucket"]
    resources = [var.raw_bucket_arn, var.research_bucket_arn]
  }
  statement {
    sid       = "DataKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.storage_kms_key_arn]
  }
}

resource "aws_iam_role" "app" {
  name               = "${var.name}-app"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

resource "aws_iam_role" "worker" {
  name               = "${var.name}-worker"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

resource "aws_iam_role" "research" {
  name               = "${var.name}-research"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

# The demo touches no AWS API, so its app role has no permissions at all.
resource "aws_iam_role_policy" "app_api" {
  count  = local.pilot ? 1 : 0
  name   = "api"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.api.json
}

# Until the worker runs as its own task, the app task hosts it and needs its permissions too.
resource "aws_iam_role_policy" "app_inprocess_worker" {
  count  = local.pilot && !var.shared_store_ready ? 1 : 0
  name   = "in-process-worker"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.worker.json
}

resource "aws_iam_role_policy" "worker" {
  name   = "worker"
  role   = aws_iam_role.worker.id
  policy = data.aws_iam_policy_document.worker.json
}

resource "aws_iam_role_policy" "research" {
  name   = "research"
  role   = aws_iam_role.research.id
  policy = data.aws_iam_policy_document.research.json
}

# --- security groups -----------------------------------------------------------------------

resource "aws_security_group" "alb" {
  name        = "${var.name}-alb"
  description = "Internal load balancer: HTTPS from CloudFront only"
  vpc_id      = var.vpc_id
}

# First apply: the CloudFront origin-facing prefix list. Once the VPC origin exists, set
# vpc_origin_security_group_id to the CloudFront-managed group to admit only this account's
# distributions (docs/CLOUD.md, step C4).
resource "aws_vpc_security_group_ingress_rule" "alb_from_cloudfront" {
  security_group_id            = aws_security_group.alb.id
  description                  = "HTTPS from CloudFront (VPC origin)"
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  prefix_list_id               = var.vpc_origin_security_group_id == "" ? var.cloudfront_origin_prefix_list_id : null
  referenced_security_group_id = var.vpc_origin_security_group_id == "" ? null : var.vpc_origin_security_group_id
}

resource "aws_vpc_security_group_egress_rule" "alb_to_app" {
  security_group_id            = aws_security_group.alb.id
  description                  = "HTTPS to the app tasks"
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}

resource "aws_security_group" "app" {
  name        = "${var.name}-app"
  description = "App tasks: HTTPS from the load balancer; HTTPS out"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "app_from_alb" {
  security_group_id            = aws_security_group.app.id
  description                  = "HTTPS from the internal load balancer"
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}

resource "aws_security_group" "worker" {
  name        = "${var.name}-worker"
  description = "Worker tasks: no inbound; HTTPS and PostgreSQL out"
  vpc_id      = var.vpc_id
}

resource "aws_security_group" "research" {
  name        = "${var.name}-research"
  description = "Research tasks: no inbound; HTTPS out"
  vpc_id      = var.vpc_id
}

# Outbound HTTPS (image pulls, logs, AWS APIs, approved providers) through NAT.
resource "aws_vpc_security_group_egress_rule" "https_out" {
  for_each = {
    app      = aws_security_group.app.id
    worker   = aws_security_group.worker.id
    research = aws_security_group.research.id
  }
  security_group_id = each.value
  description       = "HTTPS out (AWS APIs, registry, approved providers)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "postgres_out" {
  for_each = {
    app    = aws_security_group.app.id
    worker = aws_security_group.worker.id
  }
  security_group_id = each.value
  description       = "PostgreSQL inside the VPC"
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

# --- internal load balancer ----------------------------------------------------------------

resource "aws_lb" "this" {
  name                       = var.name
  internal                   = true
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = var.app_subnet_ids
  drop_invalid_header_fields = true
  enable_deletion_protection = var.alb_deletion_protection
  idle_timeout               = 60

  access_logs {
    bucket  = var.logs_bucket_name
    prefix  = "alb"
    enabled = true
  }
}

resource "aws_lb_target_group" "app" {
  name                 = "${var.name}-app"
  port                 = local.port
  protocol             = "HTTPS"
  target_type          = "ip"
  vpc_id               = var.vpc_id
  deregistration_delay = 30

  health_check {
    path                = "/v1/health"
    protocol            = "HTTPS"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = var.alb_ssl_policy
  certificate_arn   = var.origin_certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}

# --- task definitions ----------------------------------------------------------------------

resource "aws_ecs_task_definition" "app" {
  #checkov:skip=CKV_AWS_336:The demo keeps SQLite under /data in the task's writable layer; a read-only root needs the R-ENG-1 store (docs/CLOUD.md)
  family                   = "${var.name}-app"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.app_cpu
  memory                   = var.app_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.app.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([{
    name         = "app"
    image        = local.image
    essential    = true
    command      = ["axiom", "serve", "--host", "0.0.0.0", "--port", tostring(local.port), "--tls-self-signed"]
    portMappings = [{ containerPort = local.port, protocol = "tcp" }]
    environment = concat(local.base_environment, [
      { name = "FOLDMARK_WORKER", value = var.shared_store_ready ? "0" : "1" },
    ])
    secrets                = local.secrets
    readonlyRootFilesystem = false
    privileged             = false
    linuxParameters        = local.linux_parameters
    logConfiguration       = local.log_configuration["app"]
    stopTimeout            = 30
  }])
}

resource "aws_ecs_task_definition" "worker" {
  #checkov:skip=CKV_AWS_336:Same store constraint as the app task (R-ENG-1)
  family                   = "${var.name}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.worker_cpu
  memory                   = var.worker_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.worker.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([{
    name                   = "worker"
    image                  = local.image
    essential              = true
    command                = ["axiom", "worker"]
    environment            = concat(local.base_environment, [{ name = "FOLDMARK_WORKER", value = "1" }])
    secrets                = local.secrets
    readonlyRootFilesystem = false
    privileged             = false
    linuxParameters        = local.linux_parameters
    logConfiguration       = local.log_configuration["worker"]
    stopTimeout            = 60
  }])
}

resource "aws_ecs_task_definition" "research" {
  #checkov:skip=CKV_AWS_336:Research jobs write scratch files under /tmp in the writable layer
  family                   = "${var.name}-research"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.research_cpu
  memory                   = var.research_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.research.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([{
    name                   = "research"
    image                  = local.image
    essential              = true
    command                = var.research_command
    environment            = concat(local.base_environment, [{ name = "FOLDMARK_WORKER", value = "0" }])
    readonlyRootFilesystem = false
    privileged             = false
    linuxParameters        = local.linux_parameters
    logConfiguration       = local.log_configuration["research"]
  }])
}

# --- services ------------------------------------------------------------------------------

# A single writer until the shared store exists: the old task stops before the new one starts
# (minimum 0 %, maximum 100 %), so two tasks never write the same account. A failed deployment
# rolls back to the previous task definition on its own (circuit breaker).
resource "aws_ecs_service" "app" {
  name                               = "app"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.app.arn
  desired_count                      = local.running ? var.app_desired_count : 0
  launch_type                        = "FARGATE"
  platform_version                   = "LATEST"
  enable_execute_command             = false
  enable_ecs_managed_tags            = true
  propagate_tags                     = "SERVICE"
  health_check_grace_period_seconds  = 60
  deployment_minimum_healthy_percent = var.shared_store_ready ? 100 : 0
  deployment_maximum_percent         = var.shared_store_ready ? 200 : 100

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.app_subnet_ids
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.app.arn
    container_name   = "app"
    container_port   = local.port
  }

  depends_on = [aws_lb_listener.https]
}

resource "aws_ecs_service" "worker" {
  name                               = "worker"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.worker.arn
  desired_count                      = local.running ? var.worker_desired_count : 0
  launch_type                        = "FARGATE"
  platform_version                   = "LATEST"
  enable_execute_command             = false
  enable_ecs_managed_tags            = true
  propagate_tags                     = "SERVICE"
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.app_subnet_ids
    security_groups  = [aws_security_group.worker.id]
    assign_public_ip = false
  }
}

# --- research schedule (EventBridge Scheduler) ---------------------------------------------

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    sid       = "RunResearchTaskOnly"
    actions   = ["ecs:RunTask"]
    resources = ["${local.task_family_arn}/${aws_ecs_task_definition.research.family}:*"]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [aws_ecs_cluster.this.arn]
    }
  }
  statement {
    sid       = "PassResearchRoles"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.execution.arn, aws_iam_role.research.arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.name}-research-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "run-research-task"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "research" {
  name                         = "${var.name}-research"
  state                        = var.research_schedule_enabled && local.running ? "ENABLED" : "DISABLED"
  schedule_expression          = var.research_schedule
  schedule_expression_timezone = "America/Toronto"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_ecs_cluster.this.arn
    role_arn = aws_iam_role.scheduler.arn

    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.research.arn
      launch_type         = "FARGATE"
      task_count          = 1

      network_configuration {
        subnets          = var.app_subnet_ids
        security_groups  = [aws_security_group.research.id]
        assign_public_ip = false
      }
    }

    retry_policy {
      maximum_retry_attempts = 0
    }
  }
}
