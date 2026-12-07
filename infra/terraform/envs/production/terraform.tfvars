# Production: the hosted pilot. Separate AWS account. app_mode = "pilot" fails closed with the
# current build (it refuses environment=production) until R-ENG-1..3 are delivered and an
# operator authorises the cutover (docs/RUNBOOK_CUTOVER.md). Placeholders marked OPERATOR.

environment = "production"
account_id  = "000000000000" # OPERATOR: the production AWS account (never the staging one)
vpc_cidr    = "10.40.0.0/16"

nat_gateway_count = 2

app_domain                       = "app.foldmark.invalid"    # OPERATOR
origin_domain                    = "origin.foldmark.invalid" # OPERATOR
route53_zone_id                  = ""                        # OPERATOR
cloudfront_origin_prefix_list_id = "pl-00000000"             # OPERATOR

app_mode          = "pilot"
image_digest      = ""
app_desired_count = 1

enable_flow_logs   = true
container_insights = "enabled"
log_retention_days = 90

enable_database          = true
db_instance_class        = "db.t4g.small"
db_multi_az              = true
db_backup_retention_days = 14
deletion_protection      = true

enable_waf         = true
csp_enforce        = false # enforce after a staging run shows no violations
monthly_budget_usd = 400
alert_emails       = [] # OPERATOR

github_repository  = "codestarnischal/foldmark"
github_environment = "aws-production"
enable_release     = false # production receives promoted, signed images

state_bucket_name = "foldmark-production-tfstate-000000000000"                                         # from bootstrap
state_kms_key_arn = "arn:aws:kms:ca-central-1:000000000000:key/00000000-0000-0000-0000-000000000000" # from bootstrap
