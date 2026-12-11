# ------------------------------------------------------------- DynamoDB
# One table. Items: checks (id = uuid) and cache pointers (id = "url#<hash>").
# The "recent" index lists checks newest-first for the wall page.
resource "aws_dynamodb_table" "checks" {
  name         = "${local.name}-checks"
  billing_mode = "PAY_PER_REQUEST" # no idle cost; scales with traffic
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }
  attribute {
    name = "kind"
    type = "S"
  }
  attribute {
    name = "created_at"
    type = "N"
  }

  global_secondary_index {
    name            = "recent"
    hash_key        = "kind"
    range_key       = "created_at"
    projection_type = "ALL"
  }

  ttl {
    attribute_name = "ttl" # old checks are deleted automatically after 7 days
    enabled        = true
  }

  point_in_time_recovery { enabled = true }
}

# ---------------------------------------------------------------- SQS
# detonate: links waiting for a sandbox browser
# verdict:  evidence waiting to be judged
# Each has a dead-letter queue: after 3 failed attempts a message is parked
# there (and an alarm fires) instead of being retried forever.
locals {
  queues = {
    detonate = { visibility = 90 } # > the longest check (15 s load + settle + upload) with margin
    verdict  = { visibility = 120 }
  }
}

resource "aws_sqs_queue" "dlq" {
  for_each                  = local.queues
  name                      = "${local.name}-${each.key}-dlq"
  message_retention_seconds = 1209600 # 14 days to investigate
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "main" {
  for_each                   = local.queues
  name                       = "${local.name}-${each.key}"
  visibility_timeout_seconds = each.value.visibility
  message_retention_seconds  = 3600 # a check nobody picked up in an hour is useless
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 3
  })
}

# ----------------------------------------------------------------- S3
resource "aws_s3_bucket" "screenshots" {
  bucket        = "${local.name}-screenshots-${local.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "screenshots" {
  bucket                  = aws_s3_bucket.screenshots.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "screenshots" {
  bucket = aws_s3_bucket.screenshots.id
  rule {
    id     = "expire-screenshots"
    status = "Enabled"
    filter { prefix = "screenshots/" }
    expiration { days = 7 }
  }
}

# ------------------------------------------------------------- secrets
# Lets the load test skip the per-IP rate limit. Generated, never typed.
resource "random_password" "loadtest" {
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "loadtest" {
  name                    = "${local.name}/loadtest-token"
  recovery_window_in_days = 0 # allow immediate re-create after teardown
}

resource "aws_secretsmanager_secret_version" "loadtest" {
  secret_id     = aws_secretsmanager_secret.loadtest.id
  secret_string = random_password.loadtest.result
}

# ----------------------------------------------------------------- ECR
resource "aws_ecr_repository" "svc" {
  for_each             = toset(["api", "sandbox", "verdict"])
  name                 = "${local.name}/${each.key}"
  image_tag_mutability = "MUTABLE"
  force_delete         = true
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecr_lifecycle_policy" "svc" {
  for_each   = aws_ecr_repository.svc
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 10 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 }
      action       = { type = "expire" }
    }]
  })
}
