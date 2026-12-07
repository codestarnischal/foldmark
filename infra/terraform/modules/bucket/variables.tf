variable "name" {
  description = "Globally unique bucket name."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.name))
    error_message = "Bucket names are 3-63 lowercase letters, digits and hyphens."
  }
}

variable "purpose" {
  description = "What the bucket holds, recorded as a tag."
  type        = string
}

variable "data_class" {
  description = "licensed-raw, derived, backup, audit or operations."
  type        = string
  validation {
    condition     = contains(["licensed-raw", "derived", "backup", "audit", "operations"], var.data_class)
    error_message = "data_class must be licensed-raw, derived, backup, audit or operations."
  }
}

variable "kms_key_arn" {
  description = "KMS key for default encryption; empty means SSE-S3 (required for load balancer logs)."
  type        = string
}

variable "expire_days" {
  description = "Delete current objects after this many days; 0 keeps them."
  type        = number
}

variable "noncurrent_expire_days" {
  description = "Delete overwritten or deleted versions after this many days."
  type        = number
  default     = 30
}

variable "acl_enabled" {
  description = "Allow ACLs (CloudFront standard logging only)."
  type        = bool
  default     = false
}

variable "object_lock" {
  description = "Object Lock; only for approved audit data (docs/CLOUD.md)."
  type = object({
    enabled = bool
    mode    = string
    days    = number
  })
  default = {
    enabled = false
    mode    = "GOVERNANCE"
    days    = 1
  }
  validation {
    condition     = contains(["GOVERNANCE", "COMPLIANCE"], var.object_lock.mode) && var.object_lock.days >= 1
    error_message = "object_lock.mode is GOVERNANCE or COMPLIANCE and days is at least 1."
  }
}

variable "extra_policy_json" {
  description = "Additional bucket policy statements (service log delivery)."
  type        = string
  default     = ""
}
