variable "name" {
  type = string
}

variable "app_domain" {
  type = string
}

variable "origin_domain" {
  type = string
}

variable "route53_zone_id" {
  type = string
}

variable "alb_arn" {
  type = string
}

variable "alb_dns_name" {
  type = string
}

variable "alb_zone_id" {
  type = string
}

variable "viewer_certificate_arn" {
  description = "ACM certificate in us-east-1."
  type        = string
}

variable "viewer_min_tls" {
  type = string
}

variable "price_class" {
  type = string
}

variable "edge_logs_bucket_domain_name" {
  type = string
}

variable "enable_waf" {
  type = bool
}

variable "waf_rate_limit" {
  description = "Requests per 5 minutes per IP before blocking."
  type        = number
}

variable "csp_enforce" {
  description = "Enforce the content security policy; false sends it report-only."
  type        = bool
}
