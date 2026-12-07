variable "name" {
  description = "Name prefix, e.g. foldmark-staging."
  type        = string
}

variable "environment" {
  description = "staging or production."
  type        = string
}

variable "account_id" {
  description = "The AWS account that owns this environment."
  type        = string
}

variable "region" {
  description = "AWS region (ca-central-1)."
  type        = string
}

variable "cidr" {
  description = "VPC address range; /16 so each tier gets /24 subnets."
  type        = string
}

variable "azs" {
  description = "Availability zones, one subnet of each tier in each."
  type        = list(string)
}

variable "nat_gateway_count" {
  description = "0 (no outbound internet), 1 (shared) or one per zone."
  type        = number
}

variable "enable_flow_logs" {
  description = "Record VPC flow logs to CloudWatch Logs."
  type        = bool
}

variable "flow_log_traffic" {
  description = "ACCEPT, REJECT or ALL."
  type        = string
  default     = "REJECT"
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention."
  type        = number
}

variable "logs_kms_key_arn" {
  description = "KMS key for log groups."
  type        = string
}
