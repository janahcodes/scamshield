terraform {
  required_version = ">= 1.10"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }
  # Partial configuration: bucket and region come from backend.hcl
  # (written by infra/bootstrap), so the account ID is not hard-coded here.
  backend "s3" {
    key          = "scamshield/live.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "scamshield", Course = "AI255", ManagedBy = "terraform" }
  }
}

data "aws_caller_identity" "me" {}
data "aws_availability_zones" "available" { state = "available" }

locals {
  name       = "scamshield"
  account_id = data.aws_caller_identity.me.account_id
  azs        = slice(data.aws_availability_zones.available.names, 0, 2)
}
