output "viewer_certificate_arn" {
  description = "Validated when a zone is given; otherwise usable once the operator's DNS records validate it."
  value       = var.route53_zone_id == "" ? aws_acm_certificate.viewer.arn : aws_acm_certificate_validation.viewer[0].certificate_arn
}

output "origin_certificate_arn" {
  value = var.route53_zone_id == "" ? aws_acm_certificate.origin.arn : aws_acm_certificate_validation.origin[0].certificate_arn
}

output "validation_records" {
  description = "DNS records that prove control of both names (create them when no zone is given)."
  value = [
    for dvo in concat(
      tolist(aws_acm_certificate.viewer.domain_validation_options),
      tolist(aws_acm_certificate.origin.domain_validation_options),
      ) : {
      domain = dvo.domain_name
      name   = dvo.resource_record_name
      type   = dvo.resource_record_type
      value  = dvo.resource_record_value
    }
  ]
}
