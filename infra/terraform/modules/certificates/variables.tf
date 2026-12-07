variable "app_domain" {
  description = "The name people use, e.g. app.staging.example.ca (served by CloudFront)."
  type        = string
}

variable "origin_domain" {
  description = "The internal load balancer's name, e.g. origin.staging.example.ca."
  type        = string
}

variable "route53_zone_id" {
  description = "Hosted zone for validation records; empty means the operator creates them."
  type        = string
}
