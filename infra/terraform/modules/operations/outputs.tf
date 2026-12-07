output "alert_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "trail_arn" {
  value = aws_cloudtrail.this.arn
}
