# allowed_account_ids stops a staging variable file from ever being applied to the production
# account (and the reverse). us-east-1 hosts only what CloudFront requires there: the viewer
# certificate and the optional WAF web ACL.

locals {
  default_tags = {
    Project     = "foldmark"
    Environment = var.environment
    ManagedBy   = "terraform"
    Repository  = var.github_repository
  }
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]

  default_tags {
    tags = local.default_tags
  }
}

provider "aws" {
  alias               = "us_east_1"
  region              = "us-east-1"
  allowed_account_ids = [var.account_id]

  default_tags {
    tags = local.default_tags
  }
}
