# Scheduled jobs on AWS Lambda, triggered by EventBridge Scheduler.
#
#   every 5 minutes  summarise the last week of checks into one DynamoDB item
#                    (the trends page then reads one key instead of querying)
#   every hour       download the OpenPhish feed once and save it to S3 for
#                    the verdict workers
#
# A function suits this: it runs for a second or two a few hundred times a
# day, costs nothing in between, and has no container to keep alive. It runs
# outside the VPC because it only talks to AWS APIs and the public feed.

data "archive_file" "scheduler" {
  type        = "zip"
  output_path = "${path.module}/.build/scheduler.zip"

  source {
    filename = "handler.py"
    content  = file("${path.module}/../../services/scheduler/handler.py")
  }
  dynamic "source" {
    for_each = fileset("${path.module}/../../services/shared/scamshield_common", "*.py")
    content {
      filename = "scamshield_common/${source.value}"
      content  = file("${path.module}/../../services/shared/scamshield_common/${source.value}")
    }
  }
}

resource "aws_cloudwatch_log_group" "scheduler" {
  name              = "/aws/lambda/${local.name}-scheduler"
  retention_in_days = 14
}

resource "aws_iam_role" "scheduler_fn" {
  name = "${local.name}-scheduler-fn"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "scheduler_fn" {
  role = aws_iam_role.scheduler_fn.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.scheduler.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = "dynamodb:Query"
        Resource = "${aws_dynamodb_table.checks.arn}/index/recent"
      },
      {
        # Only ever writes the one summary item.
        Effect    = "Allow"
        Action    = "dynamodb:PutItem"
        Resource  = aws_dynamodb_table.checks.arn
        Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["summary#insights"] } }
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.screenshots.arn}/feeds/*"
      },
      local.xray_statement,
    ]
  })
}

resource "aws_lambda_function" "scheduler" {
  function_name    = "${local.name}-scheduler"
  role             = aws_iam_role.scheduler_fn.arn
  runtime          = "python3.12" # boto3 is included in the runtime
  architectures    = ["arm64"]    # Graviton: about 20% cheaper per GB-second
  handler          = "handler.handler"
  filename         = data.archive_file.scheduler.output_path
  source_code_hash = data.archive_file.scheduler.output_base64sha256
  memory_size      = 256
  timeout          = 60

  environment {
    variables = {
      TABLE_NAME        = aws_dynamodb_table.checks.name
      FEED_BUCKET       = aws_s3_bucket.screenshots.bucket
      METRICS_NAMESPACE = local.ns
      SERVICE_NAME      = "scheduler"
    }
  }
  tracing_config { mode = "Active" }
  depends_on = [aws_cloudwatch_log_group.scheduler]
}

# EventBridge Scheduler invokes the function with the job to run.
resource "aws_iam_role" "scheduler_invoke" {
  name = "${local.name}-scheduler-invoke"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "scheduler.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "scheduler_invoke" {
  role = aws_iam_role.scheduler_invoke.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.scheduler.arn }]
  })
}

locals {
  schedules = {
    insights = "rate(5 minutes)"
    feed     = "rate(1 hour)"
  }
}

resource "aws_scheduler_schedule" "job" {
  for_each            = local.schedules
  name                = "${local.name}-${each.key}"
  schedule_expression = each.value
  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.scheduler.arn
    role_arn = aws_iam_role.scheduler_invoke.arn
    input    = jsonencode({ job = each.key })
    retry_policy { maximum_retry_attempts = 2 }
  }
}
