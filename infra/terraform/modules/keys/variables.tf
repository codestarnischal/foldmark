variable "name" {
  description = "Name prefix, e.g. foldmark-staging."
  type        = string
}

variable "account_id" {
  description = "The AWS account that owns the keys."
  type        = string
}

variable "region" {
  description = "AWS region (ca-central-1)."
  type        = string
}

variable "trail_name" {
  description = "Name of the CloudTrail trail allowed to use the audit key."
  type        = string
}
