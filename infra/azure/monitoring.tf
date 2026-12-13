# Alerts email the operator; the workbook is the dashboard shown in the demo.
resource "azurerm_monitor_action_group" "email" {
  name                = "${local.name}-alerts"
  resource_group_name = azurerm_resource_group.main.name
  short_name          = "scamshield"
  email_receiver {
    name                    = "operator"
    email_address           = var.alert_email
    use_common_alert_schema = true
  }
  tags = local.tags
}

locals {
  alerts = {
    dead-letter = {
      description = "A queue message failed 3 times and was parked in a -poison queue"
      query       = "customMetrics | where name =~ 'DeadLettered'"
      agg         = "Count", column = null, threshold = 0, window = "PT15M", severity = 1
    }
    api-5xx = {
      description = "The API returned more than 5 server errors in 5 minutes"
      query       = "requests | where cloud_RoleName == 'api' and toint(resultCode) >= 500"
      agg         = "Count", column = null, threshold = 5, window = "PT5M", severity = 2
    }
    slow-verdicts = {
      description = "Average time from paste to verdict is over 60 seconds"
      query       = "customMetrics | where name =~ 'TimeToVerdictSeconds' | summarize avg_s = sum(value) / sum(valueCount) by bin(timestamp, 5m)"
      agg         = "Average", column = "avg_s", threshold = 60, window = "PT15M", severity = 3
    }
    failures = {
      description = "Checks or scheduled jobs are failing (exceptions in any service)"
      query       = "exceptions"
      agg         = "Count", column = null, threshold = 5, window = "PT15M", severity = 2
    }
    ai-errors = {
      description = "More than 5 AI calls failed in 15 minutes (verdicts fall back to rules-only wording)"
      query       = "customMetrics | where name =~ 'AICalls' and tostring(customDimensions.Outcome) == 'error' | summarize n = sum(value) by bin(timestamp, 5m)"
      agg         = "Total", column = "n", threshold = 5, window = "PT15M", severity = 3
    }
  }
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "a" {
  for_each             = local.alerts
  name                 = "${local.name}-${each.key}"
  resource_group_name  = azurerm_resource_group.main.name
  location             = azurerm_resource_group.main.location
  description          = each.value.description
  scopes               = [azurerm_application_insights.main.id]
  severity             = each.value.severity
  evaluation_frequency = "PT5M"
  window_duration      = each.value.window
  criteria {
    query                   = each.value.query
    time_aggregation_method = each.value.agg
    metric_measure_column   = each.value.column
    threshold               = each.value.threshold
    operator                = "GreaterThan"
    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }
  auto_mitigation_enabled = true
  action {
    action_groups = [azurerm_monitor_action_group.email.id]
  }
  tags = local.tags
}

# Budget alert on everything in the resource group.
resource "azurerm_consumption_budget_resource_group" "monthly" {
  count             = var.enable_budget ? 1 : 0
  name              = "${local.name}-monthly"
  resource_group_id = azurerm_resource_group.main.id
  amount            = var.monthly_budget_usd
  time_grain        = "Monthly"
  time_period {
    start_date = formatdate("YYYY-MM-01'T'00:00:00Z", plantimestamp())
  }
  dynamic "notification" {
    for_each = { actual50 = ["Actual", 50], actual80 = ["Actual", 80], forecast100 = ["Forecasted", 100] }
    content {
      enabled        = true
      threshold_type = notification.value[0]
      threshold      = notification.value[1]
      operator       = "GreaterThan"
      contact_emails = [var.alert_email]
    }
  }
  lifecycle {
    ignore_changes = [time_period]
  }
}

# ---------------------------------------------------------------- dashboard
resource "random_uuid" "workbook" {}

locals {
  kql = {
    verdicts = "customMetrics | where name =~ 'Verdicts' | extend level = tostring(customDimensions.Level) | summarize checks = sum(value) by level, bin(timestamp, 5m) | render timechart"
    latency  = "customMetrics | where name =~ 'TimeToVerdictSeconds' | summarize avg_seconds = sum(value) / sum(valueCount), max_seconds = max(valueMax) by bin(timestamp, 5m) | render timechart"
    cost     = "customMetrics | where name =~ 'EstimatedCostUSD' | summarize usd_per_1000_checks = 1000.0 * sum(value) / sum(valueCount), checks = sum(valueCount) by bin(timestamp, 1h) | render timechart"
    detonate = "customMetrics | where name =~ 'Detonations' | extend outcome = tostring(customDimensions.Outcome) | summarize links = sum(value) by outcome, bin(timestamp, 5m) | render columnchart"
    wait     = "customMetrics | where name =~ 'QueueWaitSeconds' | summarize avg_wait_s = sum(value) / sum(valueCount), max_wait_s = max(valueMax) by bin(timestamp, 5m) | render timechart"
    failures = "customMetrics | where name in~ ('DeadLettered', 'DetonationFailures', 'VerdictFailures', 'ReceiveErrors', 'RateLimited') | summarize n = sum(value) by name, bin(timestamp, 5m) | render columnchart"
    requests = "requests | where cloud_RoleName == 'api' | summarize requests = count(), p95_ms = percentile(duration, 95), errors = countif(toint(resultCode) >= 500) by bin(timestamp, 5m) | render timechart"
    traces   = "requests | where cloud_RoleName == 'api' and name has 'POST /api/checks' | top 20 by timestamp desc | project timestamp, operation_Id, duration, resultCode"
  }
  kql_titles = {
    verdicts = "Verdicts by level", latency = "Time from paste to verdict (s)", cost = "Estimated cost per 1,000 checks (USD)",
    detonate = "Sandbox page loads by outcome", wait = "Time links waited in the queue (s)",
    failures = "Failures, dead letters and rate limiting", requests = "API requests, p95 latency and errors",
    traces   = "Latest submissions (open an operation_Id in Transaction search for the end-to-end trace)"
  }
  workbook = {
    version = "Notebook/1.0"
    items = concat(
      [{ type = 1, content = { json = "# ScamShield\nChecks, latency, cost, scaling and failures. Data: Application Insights (custom metrics, requests, traces) and Azure Monitor (replica counts)." } }],
      [{
        type = 10
        content = {
          version      = "MetricsItem/2.0"
          size         = 0
          chartType    = 2
          resourceType = "microsoft.app/containerapps"
          metricScope  = 0
          resourceIds  = [azurerm_container_app.sandbox.id, azurerm_container_app.api.id, azurerm_container_app.verdict.id]
          timeContext  = { durationMs = 3600000 }
          metrics      = [{ namespace = "microsoft.app/containerapps", metric = "microsoft.app/containerapps--Replicas", aggregation = 3 }]
          title        = "Running replicas per app (autoscaling)"
          gridSettings = { rowLimit = 10000 }
        }
      }],
      [for k in ["verdicts", "latency", "cost", "detonate", "wait", "failures", "requests", "traces"] : {
        type = 3
        content = {
          version       = "KqlItem/1.0"
          query         = local.kql[k]
          size          = 0
          title         = local.kql_titles[k]
          timeContext   = { durationMs = 86400000 }
          queryType     = 0
          resourceType  = "microsoft.insights/components"
          visualization = k == "traces" ? "table" : null
        }
      }]
    )
    isLocked = false
  }
}

resource "azurerm_application_insights_workbook" "dashboard" {
  name                = random_uuid.workbook.result
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  display_name        = "ScamShield dashboard"
  source_id           = lower(azurerm_application_insights.main.id)
  data_json           = jsonencode(local.workbook)
  tags                = local.tags
}
