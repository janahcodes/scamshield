# One role per service, each allowed only what that service does.
# The sandbox (which runs hostile web pages) gets the least of all: it cannot
# read the database or any screenshot, and cannot call AI or any other API.

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

# --- execution role: used by ECS itself to pull images, write logs, read the secret
resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secret" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "secretsmanager:GetSecretValue"
      Resource = aws_secretsmanager_secret.loadtest.arn
    }]
  })
}

locals {
  xray_statement = {
    Effect   = "Allow"
    Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    Resource = "*" # X-Ray does not support resource-level permissions
  }
  task_roles = {
    api = [
      local.xray_statement,
      {
        Effect = "Allow"
        # UpdateItem: the shared per-connection rate-limit counters
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:DescribeTable"]
        Resource = [aws_dynamodb_table.checks.arn, "${aws_dynamodb_table.checks.arn}/index/recent"]
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = [for q in aws_sqs_queue.main : q.arn]
      },
      {
        Effect   = "Allow"
        Action   = "sqs:GetQueueAttributes"
        Resource = concat([for q in aws_sqs_queue.main : q.arn], [for q in aws_sqs_queue.dlq : q.arn])
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.screenshots.arn}/screenshots/*"
      },
      {
        # The wall page shows how many sandbox browsers are running, and with
        # scale to zero the API starts the first one when a link arrives.
        Effect   = "Allow"
        Action   = var.sandbox_min_tasks == 0 ? ["ecs:DescribeServices", "ecs:UpdateService"] : ["ecs:DescribeServices"]
        Resource = "arn:aws:ecs:${var.region}:${local.account_id}:service/${local.name}/sandbox"
      },
      {
        # Reads the text in uploaded screenshots (images are sent inline, never stored).
        Effect   = "Allow"
        Action   = "textract:DetectDocumentText"
        Resource = "*"
      },
    ]
    sandbox = [
      local.xray_statement,
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"]
        Resource = aws_sqs_queue.main["detonate"].arn
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = aws_sqs_queue.main["verdict"].arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject" # write-only: it cannot read back any screenshot
        Resource = "${aws_s3_bucket.screenshots.arn}/screenshots/*"
      },
    ]
    verdict = [
      local.xray_statement,
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"]
        Resource = aws_sqs_queue.main["verdict"].arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.checks.arn
      },
      {
        # The phishing feed copy written by the scheduled function.
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.screenshots.arn}/feeds/*"
      },
      {
        # Claude on Bedrock. Narrow Resource to the model's ARN once it is
        # shown in the Bedrock console for this account.
        Effect   = "Allow"
        Action   = ["bedrock-mantle:CreateInference"]
        Resource = "*"
      },
    ]
  }
}

resource "aws_iam_role" "task" {
  for_each           = local.task_roles
  name               = "${local.name}-${each.key}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  for_each = local.task_roles
  role     = aws_iam_role.task[each.key].id
  policy   = jsonencode({ Version = "2012-10-17", Statement = each.value })
}
