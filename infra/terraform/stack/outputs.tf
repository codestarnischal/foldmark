output "app_url" {
  value = "https://${var.app_domain}"
}

output "cloudfront_domain_name" {
  description = "Point app_domain here when DNS is not in Route 53."
  value       = module.edge.distribution_domain_name
}

output "cloudfront_distribution_id" {
  value = module.edge.distribution_id
}

output "certificate_validation_records" {
  description = "Create these DNS records when route53_zone_id is empty."
  value       = module.certificates.validation_records
}

output "ecr_repository_url" {
  value = module.service.ecr_repository_url
}

output "running_image" {
  description = "Record this before every deployment: it is the rollback target."
  value       = module.service.running_image
}

output "ecs_cluster" {
  value = module.service.cluster_name
}

output "ecs_app_service" {
  value = module.service.app_service_name
}

output "database_endpoint" {
  value = var.enable_database ? module.database[0].endpoint : ""
}

output "alert_topic_arn" {
  value = module.operations.alert_topic_arn
}

output "ci_roles" {
  description = "Set these as GitHub environment variables (docs/CLOUD.md, step C2)."
  value = {
    plan          = module.ci.plan_role_arn
    deploy        = module.ci.deploy_role_arn
    release       = module.ci.release_role_arn
    image_signing = module.ci.image_signing_key_arn
  }
}
