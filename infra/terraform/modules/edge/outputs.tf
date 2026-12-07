output "distribution_id" {
  value = aws_cloudfront_distribution.this.id
}

output "distribution_domain_name" {
  value = aws_cloudfront_distribution.this.domain_name
}

output "vpc_origin_id" {
  value = aws_cloudfront_vpc_origin.alb.id
}
