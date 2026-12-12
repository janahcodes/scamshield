# Alarms email the operator; the dashboard is what's shown in the demo.
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

locals {
  ns = "ScamShield"
  alarms = {
    detonate-dlq = {
      description = "Links failed 3 times and were parked in the dead-letter queue"
      namespace   = "AWS/SQS", metric = "ApproximateNumberOfMessagesVisible", stat = "Maximum"
      dimensions  = { QueueName = aws_sqs_queue.dlq["detonate"].name }
      threshold   = 0, periods = 1, period = 60
    }
    verdict-dlq = {
      description = "Verdicts failed 3 times and were parked in the dead-letter queue"
      namespace   = "AWS/SQS", metric = "ApproximateNumberOfMessagesVisible", stat = "Maximum"
      dimensions  = { QueueName = aws_sqs_queue.dlq["verdict"].name }
      threshold   = 0, periods = 1, period = 60
    }
    detonate-backlog-age = {
      description = "The oldest waiting link has waited over 2 minutes: sandboxes aren't keeping up"
      namespace   = "AWS/SQS", metric = "ApproximateAgeOfOldestMessage", stat = "Maximum"
      dimensions  = { QueueName = aws_sqs_queue.main["detonate"].name }
      threshold   = 120, periods = 3, period = 60
    }
    api-5xx = {
      description = "The API returned more than 5 server errors in 5 minutes"
      namespace   = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count", stat = "Sum"
      dimensions  = { LoadBalancer = aws_lb.main.arn_suffix }
      threshold   = 5, periods = 1, period = 300
    }
    ai-errors = {
      description = "More than 5 AI calls failed in 10 minutes (verdicts fall back to rules-only wording)"
      namespace   = local.ns, metric = "AICalls", stat = "Sum"
      dimensions  = { Service = "verdict", Outcome = "error" }
      threshold   = 5, periods = 1, period = 600
    }
    scheduler-errors = {
      description = "The scheduled function (trends summary, phishing feed) kept failing for 15 minutes"
      namespace   = "AWS/Lambda", metric = "Errors", stat = "Sum"
      dimensions  = { FunctionName = aws_lambda_function.scheduler.function_name }
      threshold   = 0, periods = 3, period = 300
    }
    slow-verdicts = {
      description = "Median time from paste to verdict is over 60 seconds"
      namespace   = local.ns, metric = "TimeToVerdictSeconds", stat = "p50"
      dimensions  = { Service = "verdict" }
      threshold   = 60, periods = 3, period = 60
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "a" {
  for_each            = local.alarms
  alarm_name          = "${local.name}-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = startswith(each.value.stat, "p") ? null : each.value.stat
  extended_statistic  = startswith(each.value.stat, "p") ? each.value.stat : null
  period              = each.value.period
  evaluation_periods  = each.value.periods
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching" # no traffic is not an outage
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# ------------------------------------------------------------ dashboard
locals {
  q = { for k, v in aws_sqs_queue.main : k => v.name }
  widgets = [
    { title = "Links waiting and being opened", metrics = [
      ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", local.q.detonate, { label = "waiting for a sandbox" }],
      ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", local.q.detonate, { label = "being opened" }],
      ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", local.q.verdict, { label = "waiting for a verdict" }],
    ], stat = "Maximum" },
    { title = "Running tasks (autoscaling)", metrics = [
      ["ECS/ContainerInsights", "RunningTaskCount", "ClusterName", local.name, "ServiceName", "sandbox", { label = "sandbox" }],
      ["ECS/ContainerInsights", "RunningTaskCount", "ClusterName", local.name, "ServiceName", "verdict", { label = "verdict" }],
      ["ECS/ContainerInsights", "RunningTaskCount", "ClusterName", local.name, "ServiceName", "api", { label = "api" }],
    ], stat = "Average" },
    { title = "Seconds from paste to verdict", metrics = [
      [local.ns, "TimeToVerdictSeconds", "Service", "verdict", { stat = "p50", label = "median" }],
      [local.ns, "TimeToVerdictSeconds", "Service", "verdict", { stat = "p90", label = "90th percentile" }],
      [local.ns, "QueueWaitSeconds", "Service", "sandbox", { stat = "p50", label = "median wait in queue" }],
      [local.ns, "DetonationSeconds", "Service", "sandbox", { stat = "p50", label = "median browser time" }],
    ], stat = "p50" },
    { title = "Verdicts", metrics = [
      [local.ns, "Verdicts", "Service", "verdict", "Level", "dangerous", { color = "#b3261e" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "suspicious", { color = "#9a6200" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "likely_safe", { color = "#1e7a3c" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "unknown", { color = "#5b6170" }],
    ], stat = "Sum" },
    { title = "Estimated cost per 1,000 checks (USD)", metrics = [
      [local.ns, "EstimatedCostUSD", "Service", "verdict", { id = "cost", visible = false, stat = "Sum" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "dangerous", { id = "v1", visible = false, stat = "Sum" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "suspicious", { id = "v2", visible = false, stat = "Sum" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "likely_safe", { id = "v3", visible = false, stat = "Sum" }],
      [local.ns, "Verdicts", "Service", "verdict", "Level", "unknown", { id = "v4", visible = false, stat = "Sum" }],
      [{ expression = "1000 * cost / (FILL(v1,0)+FILL(v2,0)+FILL(v3,0)+FILL(v4,0))", label = "USD per 1,000 checks" }],
    ], stat = "Sum" },
    { title = "Sandbox outcomes and AI calls", metrics = [
      [local.ns, "Detonations", "Service", "sandbox", "Outcome", "ok"],
      [local.ns, "Detonations", "Service", "sandbox", "Outcome", "error"],
      [local.ns, "Detonations", "Service", "sandbox", "Outcome", "blocked"],
      [local.ns, "BlockedRequests", "Service", "sandbox"],
      [local.ns, "AICalls", "Service", "verdict", "Outcome", "ok"],
      [local.ns, "AICalls", "Service", "verdict", "Outcome", "error"],
      [local.ns, "AICalls", "Service", "verdict", "Outcome", "refused"],
    ], stat = "Sum" },
    { title = "API traffic", metrics = [
      ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", aws_lb.main.arn_suffix, { stat = "Sum" }],
      ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", aws_lb.main.arn_suffix, { stat = "Sum" }],
      ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", aws_lb.main.arn_suffix, { stat = "p90", yAxis = "right" }],
    ], stat = "Sum" },
    { title = "Dead-letter queues (should stay at 0)", metrics = [
      for k, v in aws_sqs_queue.dlq : ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", v.name, { label = k }]
    ], stat = "Maximum" },
  ]
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [for i, w in local.widgets : {
      type   = "metric"
      x      = (i % 2) * 12
      y      = floor(i / 2) * 6
      width  = 12
      height = 6
      properties = {
        title   = w.title
        region  = var.region
        metrics = w.metrics
        stat    = w.stat
        period  = 60
        view    = "timeSeries"
        stacked = false
      }
    }]
  })
}

# ------------------------------------------------------------- budget
# Guards against an idle stack running up a bill: emails at 50% and 80% of
# the monthly limit and when the month's forecast goes over it.
resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 80]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
