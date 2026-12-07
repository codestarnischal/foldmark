variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "region" {
  type = string
}

variable "account_id" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "vpc_cidr" {
  type = string
}

variable "app_subnet_ids" {
  type = list(string)
}

variable "app_mode" {
  description = "demo (current build, SYNTHETIC) or pilot (needs R-ENG-1..3; fails closed until then)."
  type        = string
}

variable "image_digest" {
  description = "sha256:<64 hex> of the signed image to run; empty runs nothing."
  type        = string
}

variable "shared_store_ready" {
  description = "True only once the PostgreSQL store (R-ENG-1) and the worker process (R-ENG-2) exist."
  type        = bool
}

variable "cpu_architecture" {
  type = string
}

variable "app_cpu" {
  type = number
}

variable "app_memory" {
  type = number
}

variable "app_desired_count" {
  type = number
}

variable "worker_cpu" {
  type = number
}

variable "worker_memory" {
  type = number
}

variable "worker_desired_count" {
  type = number
}

variable "research_schedule_enabled" {
  type = bool
}

variable "research_schedule" {
  type = string
}

variable "research_command" {
  type = list(string)
}

variable "research_cpu" {
  type = number
}

variable "research_memory" {
  type = number
}

variable "log_retention_days" {
  type = number
}

variable "container_insights" {
  type = string
}

variable "logs_kms_key_arn" {
  type = string
}

variable "storage_kms_key_arn" {
  type = string
}

variable "audit_kms_key_arn" {
  type = string
}

variable "tokens_kms_key_arn" {
  type = string
}

variable "secrets_kms_key_arn" {
  type = string
}

variable "signing_key_arn" {
  type = string
}

variable "raw_bucket_arn" {
  type = string
}

variable "research_bucket_arn" {
  type = string
}

variable "backups_bucket_arn" {
  type = string
}

variable "audit_bucket_arn" {
  type = string
}

variable "logs_bucket_name" {
  description = "SSE-S3 bucket for load balancer access logs."
  type        = string
}

variable "db_resource_id" {
  description = "RDS resource id for IAM database authentication; empty when there is no database."
  type        = string
}

variable "origin_certificate_arn" {
  type = string
}

variable "alb_ssl_policy" {
  type = string
}

variable "alb_deletion_protection" {
  type = bool
}

variable "cloudfront_origin_prefix_list_id" {
  type = string
}

variable "vpc_origin_security_group_id" {
  type = string
}

variable "app_secrets" {
  description = "Environment variable name -> Secrets Manager ARN (values never enter Terraform)."
  type        = map(string)
}
