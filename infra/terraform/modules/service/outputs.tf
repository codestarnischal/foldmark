output "alb_arn" {
  value = aws_lb.this.arn
}

output "alb_arn_suffix" {
  value = aws_lb.this.arn_suffix
}

output "alb_dns_name" {
  value = aws_lb.this.dns_name
}

output "alb_zone_id" {
  value = aws_lb.this.zone_id
}

output "target_group_arn_suffix" {
  value = aws_lb_target_group.app.arn_suffix
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "ecr_repository_arn" {
  value = aws_ecr_repository.app.arn
}

output "cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "cluster_arn" {
  value = aws_ecs_cluster.this.arn
}

output "app_service_name" {
  value = aws_ecs_service.app.name
}

output "client_security_groups" {
  description = "Security groups that may reach the database, by role."
  value = {
    app    = aws_security_group.app.id
    worker = aws_security_group.worker.id
  }
}

output "task_role_arns" {
  value = {
    execution = aws_iam_role.execution.arn
    app       = aws_iam_role.app.arn
    worker    = aws_iam_role.worker.arn
    research  = aws_iam_role.research.arn
  }
}

output "app_log_group_name" {
  value = aws_cloudwatch_log_group.task["app"].name
}

output "running_image" {
  description = "The image the services run (a digest), or the unbuilt placeholder."
  value       = local.image
}
