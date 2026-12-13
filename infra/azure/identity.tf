# One managed identity per app, with only what that app needs.
#
#   api        read/write checks table, send to both queues, read queue depths,
#              read screenshots, read the sandbox app (replica count for the wall)
#   sandbox    receive/delete on detonate, send to verdict, WRITE-ONLY on the
#              screenshots container (custom role: it cannot read anyone's
#              screenshot), nothing on the table
#   verdict    receive/delete on verdict, read/write checks table, read feeds
#   scheduler  read/write checks table, write feeds
#
# The sandbox opens hostile pages, so it gets the least: a hijacked browser
# that somehow got its token still couldn't read the database or other files.

locals {
  apps = toset(["api", "sandbox", "verdict", "scheduler"])
}

resource "azurerm_user_assigned_identity" "app" {
  for_each            = local.apps
  name                = "${local.name}-${each.key}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
}

resource "azurerm_role_definition" "blob_writer" {
  name        = "${local.name}-blob-writer-${local.suffix}"
  scope       = azurerm_resource_group.main.id
  description = "Create and overwrite blobs only: no read, no list, no delete."
  permissions {
    data_actions = [
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/write",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/add/action",
    ]
  }
  assignable_scopes = [azurerm_resource_group.main.id]
}

locals {
  grants = {
    "api-table"            = { app = "api", role = "Storage Table Data Contributor", scope = local.scope.table }
    "api-send-detonate"    = { app = "api", role = "Storage Queue Data Message Sender", scope = local.scope.queue["detonate"] }
    "api-send-verdict"     = { app = "api", role = "Storage Queue Data Message Sender", scope = local.scope.queue["verdict"] }
    "api-queue-depths"     = { app = "api", role = "Storage Queue Data Reader", scope = local.sa_id }
    "api-read-shots"       = { app = "api", role = "Storage Blob Data Reader", scope = local.scope.container["screenshots"] }
    "sandbox-recv"         = { app = "sandbox", role = "Storage Queue Data Message Processor", scope = local.scope.queue["detonate"] }
    "sandbox-poison"       = { app = "sandbox", role = "Storage Queue Data Message Sender", scope = local.scope.queue["detonate-poison"] }
    "sandbox-send-verdict" = { app = "sandbox", role = "Storage Queue Data Message Sender", scope = local.scope.queue["verdict"] }
    "verdict-recv"         = { app = "verdict", role = "Storage Queue Data Message Processor", scope = local.scope.queue["verdict"] }
    "verdict-poison"       = { app = "verdict", role = "Storage Queue Data Message Sender", scope = local.scope.queue["verdict-poison"] }
    "verdict-table"        = { app = "verdict", role = "Storage Table Data Contributor", scope = local.scope.table }
    "verdict-feeds"        = { app = "verdict", role = "Storage Blob Data Reader", scope = local.scope.container["feeds"] }
    "scheduler-table"      = { app = "scheduler", role = "Storage Table Data Contributor", scope = local.scope.table }
    "scheduler-feeds"      = { app = "scheduler", role = "Storage Blob Data Contributor", scope = local.scope.container["feeds"] }
  }
}

resource "azurerm_role_assignment" "grant" {
  for_each             = local.grants
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.app[each.value.app].principal_id
  principal_type       = "ServicePrincipal"
  depends_on           = [azurerm_storage_queue.q, azurerm_storage_table.checks, azurerm_storage_container.c]
}

resource "azurerm_role_assignment" "sandbox_screenshot_writer" {
  scope              = local.scope.container["screenshots"]
  role_definition_id = azurerm_role_definition.blob_writer.role_definition_resource_id
  principal_id       = azurerm_user_assigned_identity.app["sandbox"].principal_id
  principal_type     = "ServicePrincipal"
  depends_on         = [azurerm_storage_container.c]
}

resource "azurerm_role_assignment" "acr_pull" {
  for_each             = local.apps
  scope                = azurerm_container_registry.main.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app[each.key].principal_id
  principal_type       = "ServicePrincipal"
}

# The wall shows how many sandbox browsers are running.
resource "azurerm_role_assignment" "api_reads_sandbox" {
  scope                = azurerm_container_app.sandbox.id
  role_definition_name = "Reader"
  principal_id         = azurerm_user_assigned_identity.app["api"].principal_id
  principal_type       = "ServicePrincipal"
}

# Role assignments take a minute or two to take effect; without this wait the
# first revision of each app can fail to pull its image.
resource "time_sleep" "rbac" {
  create_duration = "60s"
  depends_on      = [azurerm_role_assignment.grant, azurerm_role_assignment.acr_pull, azurerm_role_assignment.sandbox_screenshot_writer]
}
