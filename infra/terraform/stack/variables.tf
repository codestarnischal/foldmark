# Every value an operator chooses for one environment. envs/<environment>/terraform.tfvars sets
# them; the validations below refuse unsafe or unsupported combinations before any plan.

variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment is staging or production (separate AWS accounts)."
  }
}

variable "account_id" {
  description = "The AWS account for this environment; the provider refuses any other."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id is a 12-digit AWS account number."
  }
}

variable "region" {
  type    = string
  default = "ca-central-1"
  validation {
    condition     = var.region == "ca-central-1"
    error_message = "Foldmark's first stack is in ca-central-1 (Canada Central); another Region is an operator decision."
  }
}

variable "azs" {
  type    = list(string)
  default = ["ca-central-1a", "ca-central-1b"]
  validation {
    condition     = length(var.azs) >= 2 && alltrue([for az in var.azs : startswith(az, "ca-central-1")])
    error_message = "Use at least two ca-central-1 availability zones."
  }
}

variable "vpc_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.vpc_cidr)) && endswith(var.vpc_cidr, "/16")
    error_message = "vpc_cidr is a /16."
  }
}

variable "nat_gateway_count" {
  description = "1 shares one NAT gateway (cheaper); one per zone survives a zone failure."
  type        = number
  validation {
    condition     = var.nat_gateway_count >= 1 && var.nat_gateway_count <= 3
    error_message = "Tasks need outbound HTTPS for the registry and logs: use 1 to 3 NAT gateways."
  }
}

variable "app_domain" {
  description = "The name people use (CloudFront), e.g. app.staging.example.ca."
  type        = string
  validation {
    condition     = can(regex("^([a-z0-9-]+\\.)+[a-z]{2,}$", var.app_domain))
    error_message = "app_domain is a lowercase DNS name."
  }
}

variable "origin_domain" {
  description = "The internal load balancer's name; its certificate must match it."
  type        = string
  validation {
    condition     = can(regex("^([a-z0-9-]+\\.)+[a-z]{2,}$", var.origin_domain)) && var.origin_domain != var.app_domain
    error_message = "origin_domain is a lowercase DNS name different from app_domain."
  }
}

variable "route53_zone_id" {
  description = "Hosted zone for certificate validation and the two records; empty means manual DNS."
  type        = string
  default     = ""
}

variable "cloudfront_origin_prefix_list_id" {
  description = "com.amazonaws.global.cloudfront.origin-facing in this Region (aws ec2 describe-managed-prefix-lists)."
  type        = string
  validation {
    condition     = can(regex("^pl-[0-9a-f]{8,17}$", var.cloudfront_origin_prefix_list_id))
    error_message = "cloudfront_origin_prefix_list_id looks like pl-0123abcd."
  }
}

variable "vpc_origin_security_group_id" {
  description = "After the first apply: CloudFront-VPCOrigins-Service-SG, to admit only this account's distributions."
  type        = string
  default     = ""
  validation {
    condition     = var.vpc_origin_security_group_id == "" || can(regex("^sg-[0-9a-f]{8,17}$", var.vpc_origin_security_group_id))
    error_message = "vpc_origin_security_group_id is empty or looks like sg-0123abcd."
  }
}

variable "app_mode" {
  description = "demo: the current SYNTHETIC build. pilot: the hosted pilot (fails closed until R-ENG-1..3)."
  type        = string
  validation {
    condition     = contains(["demo", "pilot"], var.app_mode) && (var.environment != "production" || var.app_mode == "pilot")
    error_message = "app_mode is demo or pilot, and production never runs the public demo."
  }
}

variable "image_digest" {
  description = "sha256 digest of a signed image from the release workflow; empty deploys infrastructure only."
  type        = string
  default     = ""
  validation {
    condition     = var.image_digest == "" || can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "image_digest is sha256:<64 hex>; tags are not accepted."
  }
}

variable "shared_store_ready" {
  description = "True once the PostgreSQL store and the worker process exist (R-ENG-1, R-ENG-2)."
  type        = bool
  default     = false
  validation {
    condition     = !var.shared_store_ready
    error_message = "R-ENG-1 and R-ENG-2 are not delivered: the stores are SQLite and `axiom worker` refuses to run. Lift this check in the change that delivers them."
  }
}

variable "cpu_architecture" {
  type    = string
  default = "X86_64"
  validation {
    condition     = contains(["X86_64", "ARM64"], var.cpu_architecture)
    error_message = "cpu_architecture is X86_64 or ARM64 (ARM64 needs an arm64 image)."
  }
}

variable "app_cpu" {
  type    = number
  default = 512
  validation {
    condition     = contains([256, 512, 1024, 2048], var.app_cpu)
    error_message = "app_cpu is 256, 512, 1024 or 2048 CPU units; more needs an operator decision."
  }
}

variable "app_memory" {
  type    = number
  default = 1024
  validation {
    condition     = var.app_memory >= 512 && var.app_memory <= 4096
    error_message = "app_memory is 512 to 4096 MiB."
  }
}

variable "app_desired_count" {
  type    = number
  default = 1
  validation {
    condition     = var.app_desired_count >= 0 && (var.app_desired_count <= 1 || (var.shared_store_ready && var.app_desired_count <= 4))
    error_message = "One app task until the shared store exists (SQLite has one writer); at most 4 after."
  }
}

variable "worker_cpu" {
  type    = number
  default = 512
  validation {
    condition     = contains([256, 512, 1024, 2048], var.worker_cpu)
    error_message = "worker_cpu is one of 256, 512, 1024 or 2048 units."
  }
}

variable "worker_memory" {
  type    = number
  default = 1024
  validation {
    condition     = var.worker_memory >= 512 && var.worker_memory <= 4096
    error_message = "worker_memory is between 512 and 4096 MiB."
  }
}

variable "worker_desired_count" {
  type    = number
  default = 0
  validation {
    condition     = var.worker_desired_count == 0 || (var.shared_store_ready && var.worker_desired_count <= 2)
    error_message = "A separate worker needs the shared store (R-ENG-1, R-ENG-2); at most 2 after."
  }
}

variable "research_schedule_enabled" {
  type    = bool
  default = false
}

variable "research_schedule" {
  description = "EventBridge Scheduler expression in America/Toronto time (after the 16:00 close)."
  type        = string
  default     = "cron(30 18 ? * MON-FRI *)"
}

variable "research_command" {
  description = "Research job command. The default replays the SYNTHETIC forecast jobs; licensed data replaces it."
  type        = list(string)
  default     = ["axiom", "forecast", "--db", "/tmp/engine.sqlite"]
}

variable "research_cpu" {
  type    = number
  default = 1024
  validation {
    condition     = var.research_cpu <= 4096
    error_message = "Research tasks are capped at 4 vCPU."
  }
}

variable "research_memory" {
  type    = number
  default = 2048
  validation {
    condition     = var.research_memory <= 8192
    error_message = "Research tasks are capped at 8 GiB."
  }
}

variable "log_retention_days" {
  type    = number
  default = 30
  validation {
    condition     = contains([7, 14, 30, 60, 90, 180, 365], var.log_retention_days)
    error_message = "log_retention_days is 7, 14, 30, 60, 90, 180 or 365."
  }
}

variable "access_log_retention_days" {
  description = "Load balancer and CloudFront access logs in S3."
  type        = number
  default     = 90
}

variable "trail_retention_days" {
  type    = number
  default = 365
}

variable "enable_flow_logs" {
  type = bool
}

variable "container_insights" {
  type    = string
  default = "disabled"
  validation {
    condition     = contains(["disabled", "enabled", "enhanced"], var.container_insights)
    error_message = "container_insights is disabled, enabled or enhanced."
  }
}

variable "enable_database" {
  type = bool
  validation {
    condition     = var.environment != "production" || var.enable_database
    error_message = "Production keeps account state in RDS PostgreSQL."
  }
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
  validation {
    condition     = contains(["db.t4g.micro", "db.t4g.small", "db.t4g.medium", "db.m7g.large"], var.db_instance_class)
    error_message = "db_instance_class is a reviewed Graviton class; a larger one needs an operator decision."
  }
}

variable "db_multi_az" {
  type    = bool
  default = false
}

variable "db_backup_retention_days" {
  type    = number
  default = 7
  validation {
    condition     = var.db_backup_retention_days >= 7 && var.db_backup_retention_days <= 35
    error_message = "db_backup_retention_days is between 7 and 35."
  }
}

variable "deletion_protection" {
  description = "Load balancer and database deletion protection."
  type        = bool
  validation {
    condition     = var.environment != "production" || var.deletion_protection
    error_message = "Production keeps deletion protection on."
  }
}

variable "alb_ssl_policy" {
  type    = string
  default = "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09"
  validation {
    condition = contains([
      "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09",
      "ELBSecurityPolicy-TLS13-1-3-PQ-2025-09",
    ], var.alb_ssl_policy)
    error_message = "Use a post-quantum hybrid ALB policy (docs/SECURITY.md, hop 3)."
  }
}

variable "viewer_min_tls" {
  type    = string
  default = "TLSv1.2_2025"
  validation {
    condition     = contains(["TLSv1.2_2021", "TLSv1.2_2025", "TLSv1.3_2025"], var.viewer_min_tls)
    error_message = "viewer_min_tls is TLSv1.2_2021, TLSv1.2_2025 or TLSv1.3_2025."
  }
}

variable "price_class" {
  description = "PriceClass_100 serves from North American and European edges (includes Canada)."
  type        = string
  default     = "PriceClass_100"
  validation {
    condition     = contains(["PriceClass_100", "PriceClass_200"], var.price_class)
    error_message = "price_class is PriceClass_100 or PriceClass_200; PriceClass_All needs an operator decision."
  }
}

variable "enable_waf" {
  type = bool
}

variable "waf_rate_limit" {
  description = "Requests per client IP per 5 minutes before the WAF blocks."
  type        = number
  default     = 1000
  validation {
    condition     = var.waf_rate_limit >= 100 && var.waf_rate_limit <= 20000
    error_message = "waf_rate_limit is between 100 and 20000 requests per 5 minutes."
  }
}

variable "csp_enforce" {
  type    = bool
  default = false
}

variable "monthly_budget_usd" {
  type = number
  validation {
    condition     = var.monthly_budget_usd > 0 && var.monthly_budget_usd <= 5000
    error_message = "monthly_budget_usd is between 1 and 5000; more needs an operator decision."
  }
}

variable "alert_emails" {
  type    = list(string)
  default = []
}

variable "p95_latency_seconds" {
  type    = number
  default = 1.0
}

variable "max_5xx_per_5min" {
  type    = number
  default = 5
}

variable "github_repository" {
  description = "owner/name; only its workflows can assume the CI roles."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", var.github_repository))
    error_message = "github_repository is owner/name."
  }
}

variable "github_environment" {
  description = "The protected GitHub environment (required reviewers) whose jobs may apply."
  type        = string
}

variable "create_oidc_provider" {
  type    = bool
  default = true
}

variable "existing_oidc_provider_arn" {
  type    = string
  default = ""
}

variable "state_bucket_name" {
  description = "From the bootstrap configuration."
  type        = string
}

variable "state_kms_key_arn" {
  description = "From the bootstrap configuration."
  type        = string
}

variable "enable_release" {
  description = "Build and sign images in this account (staging only)."
  type        = bool
}

variable "raw_retention_days" {
  description = "Licensed raw data: 0 keeps it; set from the provider licence."
  type        = number
  default     = 0
}

variable "backups_retention_days" {
  type    = number
  default = 35
}

variable "audit_object_lock" {
  description = "Object Lock for audit records: off until retention, privacy deletion, key recovery and legal-hold owners approve (record the approval)."
  type = object({
    enabled  = bool
    mode     = string
    days     = number
    approval = string
  })
  default = {
    enabled  = false
    mode     = "GOVERNANCE"
    days     = 1
    approval = ""
  }
  validation {
    condition     = !var.audit_object_lock.enabled || length(trimspace(var.audit_object_lock.approval)) > 0
    error_message = "Enabling Object Lock needs a recorded approval reference (docs/CLOUD.md)."
  }
}

variable "app_secrets" {
  description = "Environment variable name -> Secrets Manager ARN. Values never enter Terraform."
  type        = map(string)
  default     = {}
}
