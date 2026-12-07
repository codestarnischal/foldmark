variable "name" {
  description = "Instance identifier and name prefix."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Private data subnets (no internet route)."
  type        = list(string)
}

variable "client_security_groups" {
  description = "Security groups allowed to connect, by role name (static keys)."
  type        = map(string)
}

variable "kms_key_arn" {
  description = "The database key: storage, snapshots and the master-user secret."
  type        = string
}

variable "logs_kms_key_arn" {
  type = string
}

variable "engine_major" {
  description = "PostgreSQL major version."
  type        = string
  default     = "17"
}

variable "instance_class" {
  type = string
  validation {
    condition     = can(regex("^db\\.(t4g|m7g|r7g)\\.", var.instance_class))
    error_message = "Use a Graviton class (t4g, m7g, r7g); larger classes need an operator decision."
  }
}

variable "allocated_storage" {
  description = "Initial gp3 storage, GiB."
  type        = number
  default     = 20
}

variable "max_allocated_storage" {
  description = "Storage autoscaling ceiling, GiB (caps runaway growth and spend)."
  type        = number
  default     = 100
  validation {
    condition     = var.max_allocated_storage <= 500
    error_message = "A ceiling above 500 GiB needs an operator decision."
  }
}

variable "multi_az" {
  type = bool
}

variable "backup_retention_days" {
  type = number
  validation {
    condition     = var.backup_retention_days >= 7 && var.backup_retention_days <= 35
    error_message = "Keep 7 to 35 days of automated backups."
  }
}

variable "deletion_protection" {
  type = bool
}

variable "log_retention_days" {
  type = number
}
