output "plan_role_arn" {
  value = aws_iam_role.plan.arn
}

output "deploy_role_arn" {
  value = aws_iam_role.deploy.arn
}

output "release_role_arn" {
  value = var.enable_release ? aws_iam_role.release[0].arn : ""
}

output "image_signing_key_arn" {
  value = var.enable_release ? aws_kms_key.image_signing[0].arn : ""
}
