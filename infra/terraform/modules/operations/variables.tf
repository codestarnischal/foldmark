variable "name" {
  type = string
}

variable "account_id" {
  type = string
}

variable "trail_bucket_name" {
  type = string
}

variable "audit_bucket_arn" {
  type = string
}

variable "audit_kms_key_arn" {
  type = string
}

variable "logs_kms_key_arn" {
  type = string
}

variable "alert_emails" {
  description = "Addresses for alarm and budget e-mails (each must confirm its subscription)."
  type        = list(string)
}

variable "alb_arn_suffix" {
  type = string
}

variable "target_group_arn_suffix" {
  type = string
}

variable "app_log_group_name" {
  type = string
}

variable "db_identifier" {
  description = "RDS instance identifier; empty when there is no database."
  type        = string
}

variable "p95_latency_seconds" {
  type = number
}

variable "max_5xx_per_5min" {
  type = number
}

variable "monthly_budget_usd" {
  type = number
}
