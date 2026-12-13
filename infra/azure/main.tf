# ScamShield on Azure.
#
#   api      Container App with public HTTPS ingress, scales on concurrent requests
#   sandbox  Container App in its OWN environment (no ingress, nothing else in
#            it), scales 0..N with KEDA on the detonate queue's backlog per replica
#   verdict  Container App, scales with KEDA on the verdict queue
#   jobs     Container Apps jobs on cron schedules (trends summary, phishing
#            feed) and one manual job for the sandbox isolation self-test
#
# State: one storage account holds the queues (Storage Queues + "-poison"
# dead-letter queues), the database (Table Storage) and files (Blob Storage).
# Every app has its own user-assigned managed identity with only the roles it
# needs, scoped to single queues, tables or containers (identity.tf).

terraform {
  required_version = ">= 1.10"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.20" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
    time    = { source = "hashicorp/time", version = "~> 0.12" }
  }
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = false # teardown removes everything
    }
  }
  subscription_id = var.subscription_id
}

data "azurerm_client_config" "me" {}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

locals {
  name   = "scamshield"
  suffix = random_string.suffix.result
  tags   = { Project = "scamshield", Course = "AI255", ManagedBy = "terraform" }
  images = { for s in ["api", "sandbox", "verdict"] : s => "${azurerm_container_registry.main.login_server}/scamshield/${s}:${var.image_tag}" }
}

resource "azurerm_resource_group" "main" {
  name     = "${local.name}-rg"
  location = var.location
  tags     = local.tags
}

# ------------------------------------------------------------ observability
resource "azurerm_log_analytics_workspace" "main" {
  name                = "${local.name}-logs"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 1 # hard cap on log ingestion cost
  tags                = local.tags
}

resource "azurerm_application_insights" "main" {
  name                = "${local.name}-insights"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  workspace_id        = azurerm_log_analytics_workspace.main.id
  application_type    = "web"
  tags                = local.tags
}

# ------------------------------------------------------------------ registry
resource "azurerm_container_registry" "main" {
  name                = "${local.name}${local.suffix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Basic"
  admin_enabled       = false # apps pull with their managed identity
  tags                = local.tags
}
