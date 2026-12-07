variable "name" {
  type = string
}

variable "github_repository" {
  description = "owner/name of the repository whose workflows may assume these roles."
  type        = string
}

variable "github_environment" {
  description = "Protected GitHub environment whose jobs may deploy (required reviewers)."
  type        = string
}

variable "create_oidc_provider" {
  description = "False when the account already has the GitHub OIDC provider."
  type        = bool
}

variable "existing_oidc_provider_arn" {
  type = string
}

variable "state_bucket_name" {
  type = string
}

variable "state_kms_key_arn" {
  type = string
}

variable "ecr_repository_arn" {
  type = string
}

variable "storage_kms_key_arn" {
  type = string
}

variable "enable_release" {
  description = "Build, push and sign images in this account (staging); production receives promoted images."
  type        = bool
}
