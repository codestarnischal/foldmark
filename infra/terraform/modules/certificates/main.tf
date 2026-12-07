# ECDSA P-256 certificates from ACM: one for viewers (CloudFront requires us-east-1) and one for
# the internal load balancer's origin name (ca-central-1). Both are classical certificates; no
# public post-quantum certificate exists to use (docs/SECURITY.md). DNS validation records are
# created when a Route 53 zone is given; otherwise the operator creates them from the outputs.

terraform {
  required_providers {
    aws = {
      source                = "hashicorp/aws"
      configuration_aliases = [aws.us_east_1]
    }
  }
}

resource "aws_acm_certificate" "viewer" {
  provider          = aws.us_east_1
  domain_name       = var.app_domain
  validation_method = "DNS"
  key_algorithm     = "EC_prime256v1"
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_acm_certificate" "origin" {
  domain_name       = var.origin_domain
  validation_method = "DNS"
  key_algorithm     = "EC_prime256v1"
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "validation" {
  for_each = var.route53_zone_id == "" ? {} : {
    for dvo in concat(
      tolist(aws_acm_certificate.viewer.domain_validation_options),
      tolist(aws_acm_certificate.origin.domain_validation_options),
      ) : dvo.domain_name => {
      name   = dvo.resource_record_name
      record = dvo.resource_record_value
      type   = dvo.resource_record_type
    }
  }
  zone_id         = var.route53_zone_id
  name            = each.value.name
  type            = each.value.type
  records         = [each.value.record]
  ttl             = 300
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "viewer" {
  count                   = var.route53_zone_id == "" ? 0 : 1
  provider                = aws.us_east_1
  certificate_arn         = aws_acm_certificate.viewer.arn
  validation_record_fqdns = [for domain, record in aws_route53_record.validation : record.fqdn if domain == var.app_domain]
}

resource "aws_acm_certificate_validation" "origin" {
  count                   = var.route53_zone_id == "" ? 0 : 1
  certificate_arn         = aws_acm_certificate.origin.arn
  validation_record_fqdns = [for domain, record in aws_route53_record.validation : record.fqdn if domain == var.origin_domain]
}
