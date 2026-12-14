# Container Apps: serverless containers; Azure runs the machines and KEDA
# does the scaling.

resource "azurerm_container_app_environment" "main" {
  name                       = "${local.name}-env"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  tags                       = local.tags
}

# With sandbox_own_environment the sandbox gets an environment of its own:
# nothing else runs in it, so a hijacked browser has no neighbours on the
# environment's internal network. Container Apps take their region from the
# resource group, so that environment has its own resource group too.
# Free/trial subscriptions allow ONE environment, so by default the sandbox
# shares "main"; it still has no ingress, an identity that can only write
# screenshots, and the in-browser guard that refuses private addresses.
resource "azurerm_resource_group" "sandbox" {
  count    = var.sandbox_own_environment ? 1 : 0
  name     = "${local.name}-sandbox-rg"
  location = var.sandbox_location
  tags     = local.tags
}

resource "azurerm_container_app_environment" "sandbox" {
  count                      = var.sandbox_own_environment ? 1 : 0
  name                       = "${local.name}-sandbox-env"
  location                   = azurerm_resource_group.sandbox[0].location
  resource_group_name        = azurerm_resource_group.sandbox[0].name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  tags                       = local.tags
}

locals {
  sandbox_env_id   = var.sandbox_own_environment ? azurerm_container_app_environment.sandbox[0].id : azurerm_container_app_environment.main.id
  sandbox_rg       = var.sandbox_own_environment ? azurerm_resource_group.sandbox[0].name : azurerm_resource_group.main.name
  sandbox_location = var.sandbox_own_environment ? azurerm_resource_group.sandbox[0].location : azurerm_resource_group.main.location
}

resource "random_password" "loadtest" {
  length  = 32
  special = false
}

locals {
  public_url = "https://${local.name}-api.${azurerm_container_app_environment.main.default_domain}"
  demo_url   = trimsuffix(azurerm_storage_account.demo.primary_web_endpoint, "/")

  common_env = {
    CLOUD                 = "azure"
    TRACING               = "azure"
    AZURE_STORAGE_ACCOUNT = azurerm_storage_account.main.name
    TABLE_NAME            = "checks"
    SCREENSHOT_BUCKET     = "screenshots"
    KEEP_DAYS             = tostring(var.keep_days)
  }
  # Trigger for KEDA's queue scaler; only the scaler sees it, not the code.
  storage_conn = azurerm_storage_account.main.primary_connection_string
}

# ------------------------------------------------------------------- api
resource "azurerm_container_app" "api" {
  name                         = "${local.name}-api"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app["api"].id]
  }
  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app["api"].id
  }
  secret {
    name  = "appinsights"
    value = azurerm_application_insights.main.connection_string
  }
  secret {
    name  = "loadtest-token"
    value = random_password.loadtest.result
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "auto"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 1
    max_replicas = 5
    http_scale_rule {
      name                = "concurrent-requests"
      concurrent_requests = "30"
    }
    container {
      name   = "api"
      image  = local.images["api"]
      cpu    = 0.5
      memory = "1Gi"
      dynamic "env" {
        for_each = merge(local.common_env, {
          AZURE_CLIENT_ID = azurerm_user_assigned_identity.app["api"].client_id
          PUBLIC_URL      = local.public_url
          DEMO_BASE_URL   = local.demo_url
          OCR_PROVIDER    = "tesseract" # text in uploaded screenshots, read in memory
          SANDBOX_APP_ID  = azurerm_container_app.sandbox.id
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "appinsights"
      }
      env {
        name        = "LOADTEST_TOKEN"
        secret_name = "loadtest-token"
      }
      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/healthz"
      }
      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/readyz"
      }
    }
  }
  depends_on = [time_sleep.rbac]
}

# --------------------------------------------------------------- sandbox
resource "azurerm_container_app" "sandbox" {
  name                         = "${local.name}-sandbox"
  container_app_environment_id = local.sandbox_env_id
  resource_group_name          = local.sandbox_rg
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app["sandbox"].id]
  }
  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app["sandbox"].id
  }
  secret {
    name  = "appinsights"
    value = azurerm_application_insights.main.connection_string
  }
  secret {
    name  = "storage-conn"
    value = local.storage_conn
  }

  template {
    min_replicas = var.sandbox_min_replicas
    max_replicas = var.sandbox_max_replicas
    # Backlog per replica: KEDA adds a browser for every N links waiting.
    custom_scale_rule {
      name             = "detonate-backlog"
      custom_rule_type = "azure-queue"
      metadata = {
        queueName   = "detonate"
        queueLength = tostring(var.sandbox_backlog_per_replica)
        accountName = azurerm_storage_account.main.name
      }
      authentication {
        secret_name       = "storage-conn"
        trigger_parameter = "connection"
      }
    }
    container {
      name   = "sandbox"
      image  = local.images["sandbox"]
      cpu    = 1
      memory = "2Gi"
      dynamic "env" {
        for_each = merge(local.common_env, {
          AZURE_CLIENT_ID = azurerm_user_assigned_identity.app["sandbox"].client_id
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "appinsights"
      }
    }
  }
  depends_on = [time_sleep.rbac]
}

# --------------------------------------------------------------- verdict
resource "azurerm_container_app" "verdict" {
  name                         = "${local.name}-verdict"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app["verdict"].id]
  }
  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app["verdict"].id
  }
  secret {
    name  = "appinsights"
    value = azurerm_application_insights.main.connection_string
  }
  secret {
    name  = "storage-conn"
    value = local.storage_conn
  }
  secret {
    name  = "anthropic-key"
    value = var.anthropic_api_key != "" ? var.anthropic_api_key : "unset"
  }

  template {
    # Scales to zero like the browsers: a verdict only exists after a browser
    # run, so the worker starts while the first page is still being opened.
    min_replicas = 0
    max_replicas = 5
    custom_scale_rule {
      name             = "verdict-backlog"
      custom_rule_type = "azure-queue"
      metadata = {
        queueName   = "verdict"
        queueLength = "10"
        accountName = azurerm_storage_account.main.name
      }
      authentication {
        secret_name       = "storage-conn"
        trigger_parameter = "connection"
      }
    }
    container {
      name   = "verdict"
      image  = local.images["verdict"]
      cpu    = 0.25
      memory = "0.5Gi"
      dynamic "env" {
        for_each = merge(local.common_env, {
          AZURE_CLIENT_ID = azurerm_user_assigned_identity.app["verdict"].client_id
          AI_PROVIDER     = var.ai_provider
          FEED_BUCKET     = "feeds" # phishing feed copy written by the scheduled job
          # Container Apps consumption prices, for the per-check cost metric:
          # active vCPU-second $0.000024, GiB-second $0.000003.
          SANDBOX_USD_PER_S = "0.00003"   # 1 vCPU + 2 GiB
          VERDICT_USD_PER_S = "0.0000075" # 0.25 vCPU + 0.5 GiB
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "appinsights"
      }
      env {
        name        = "ANTHROPIC_API_KEY"
        secret_name = "anthropic-key"
      }
    }
  }
  depends_on = [time_sleep.rbac]
}

# ------------------------------------------------------------------ jobs
# Serverless scheduled work: a container starts on the schedule, does the
# job and exits; nothing runs (or is billed) in between.
locals {
  scheduled_jobs = {
    insights = { cron = "*/5 * * * *", job = "insights" } # trends summary + purge of old checks
    feed     = { cron = "7 * * * *", job = "feed" }       # hourly phishing feed copy
  }
}

resource "azurerm_container_app_job" "scheduled" {
  for_each                     = local.scheduled_jobs
  name                         = "${local.name}-job-${each.key}"
  location                     = azurerm_resource_group.main.location
  resource_group_name          = azurerm_resource_group.main.name
  container_app_environment_id = azurerm_container_app_environment.main.id
  replica_timeout_in_seconds   = 300
  replica_retry_limit          = 1
  tags                         = local.tags

  schedule_trigger_config {
    cron_expression          = each.value.cron
    parallelism              = 1
    replica_completion_count = 1
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app["scheduler"].id]
  }
  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app["scheduler"].id
  }
  secret {
    name  = "appinsights"
    value = azurerm_application_insights.main.connection_string
  }
  template {
    container {
      name    = "job"
      image   = local.images["verdict"]
      cpu     = 0.25
      memory  = "0.5Gi"
      command = ["python", "scheduler/handler.py", each.value.job]
      dynamic "env" {
        for_each = merge(local.common_env, {
          AZURE_CLIENT_ID = azurerm_user_assigned_identity.app["scheduler"].client_id
          FEED_BUCKET     = "feeds"
          SERVICE_NAME    = "scheduler"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "appinsights"
      }
    }
  }
  depends_on = [time_sleep.rbac]
}

# Run on demand (scripts/azure/isolation-test.sh): the sandbox image with the
# sandbox identity, in the sandbox environment, proving what it CANNOT do.
resource "azurerm_container_app_job" "selftest" {
  name                         = "${local.name}-job-selftest"
  location                     = local.sandbox_location
  resource_group_name          = local.sandbox_rg
  container_app_environment_id = local.sandbox_env_id
  replica_timeout_in_seconds   = 300
  replica_retry_limit          = 0
  tags                         = local.tags

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app["sandbox"].id]
  }
  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.app["sandbox"].id
  }
  template {
    container {
      name    = "selftest"
      image   = local.images["sandbox"]
      cpu     = 1
      memory  = "2Gi"
      command = ["python3", "-m", "sandbox.selftest"]
      dynamic "env" {
        for_each = merge(local.common_env, {
          AZURE_CLIENT_ID = azurerm_user_assigned_identity.app["sandbox"].client_id
          TRACING         = "off"
          # A private address: with no shared network the sandbox can't reach it.
          SELFTEST_INTERNAL_TARGETS = "10.0.0.1:80"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  depends_on = [time_sleep.rbac]
}
