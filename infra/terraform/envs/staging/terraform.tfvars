# Staging: the current SYNTHETIC demo build hosted in ca-central-1, so the real hops (CloudFront,
# the load balancer's post-quantum policy, the task certificate) can be measured. Placeholders
# marked OPERATOR must be replaced before a real plan; the offline dry plan accepts them.

environment = "staging"
account_id  = "000000000000" # OPERATOR: the staging AWS account
vpc_cidr    = "10.41.0.0/16"

nat_gateway_count = 1

app_domain                       = "app.staging.foldmark.invalid"    # OPERATOR: a name Foldmark controls
origin_domain                    = "origin.staging.foldmark.invalid" # OPERATOR
route53_zone_id                  = ""                                # OPERATOR: hosted zone id, or create the records by hand
cloudfront_origin_prefix_list_id = "pl-00000000"                     # OPERATOR: see docs/CLOUD.md step C3

app_mode          = "demo"
image_digest      = "" # set per deployment by the deploy workflow
app_desired_count = 1

enable_flow_logs   = false
container_insights = "disabled"
log_retention_days = 30

enable_database     = false
deletion_protection = false

enable_waf         = false
monthly_budget_usd = 150
alert_emails       = [] # OPERATOR: who receives alarms and budget alerts

github_repository  = "codestarnischal/foldmark"
github_environment = "aws-staging"
enable_release     = true

state_bucket_name = "foldmark-staging-tfstate-000000000000"                                            # from bootstrap
state_kms_key_arn = "arn:aws:kms:ca-central-1:000000000000:key/00000000-0000-0000-0000-000000000000" # from bootstrap
