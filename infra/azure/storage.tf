# One storage account: queues, the checks table and the file containers.
resource "azurerm_storage_account" "main" {
  name                            = "${local.name}${local.suffix}"
  location                        = azurerm_resource_group.main.location
  resource_group_name             = azurerm_resource_group.main.name
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  # Apps sign in with managed identities. The account key is used only by
  # KEDA's queue scaler (a Container Apps secret, never given to the code).
  shared_access_key_enabled = true
  tags                      = local.tags
}

locals {
  queues     = ["detonate", "verdict"]
  all_queues = concat(local.queues, [for q in local.queues : "${q}-poison"])
}

resource "azurerm_storage_queue" "q" {
  for_each             = toset(local.all_queues)
  name                 = each.key
  storage_account_name = azurerm_storage_account.main.name
}

resource "azurerm_storage_table" "checks" {
  name                 = "checks"
  storage_account_name = azurerm_storage_account.main.name
}

resource "azurerm_storage_container" "c" {
  for_each              = toset(["screenshots", "feeds"])
  name                  = each.key
  storage_account_id    = azurerm_storage_account.main.id
  container_access_type = "private"
}

# Screenshots are evidence for a few days, not an archive.
resource "azurerm_storage_management_policy" "expire" {
  storage_account_id = azurerm_storage_account.main.id
  rule {
    name    = "expire-screenshots"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["screenshots/"]
    }
    actions {
      base_blob {
        delete_after_days_since_modification_greater_than = var.keep_days
      }
    }
  }
}

locals {
  sa_id = azurerm_storage_account.main.id
  scope = {
    table     = "${local.sa_id}/tableServices/default/tables/checks"
    queue     = { for q in local.all_queues : q => "${local.sa_id}/queueServices/default/queues/${q}" }
    container = { for c in ["screenshots", "feeds"] : c => "${local.sa_id}/blobServices/default/containers/${c}" }
  }
}

# --------------------------------------------------- fictional demo pages
# A separate account with static website hosting, so the scam test pages
# have nothing to do with the real data.
resource "azurerm_storage_account" "demo" {
  name                     = "${local.name}demo${local.suffix}"
  location                 = azurerm_resource_group.main.location
  resource_group_name      = azurerm_resource_group.main.name
  account_tier             = "Standard"
  account_replication_type = "LRS"
  min_tls_version          = "TLS1_2"
  tags                     = local.tags
}

resource "azurerm_storage_account_static_website" "demo" {
  storage_account_id = azurerm_storage_account.demo.id
  index_document     = "index.html"
}

locals {
  demo_dir   = "${path.module}/../../demo-sites"
  mime_types = { html = "text/html", css = "text/css", js = "application/javascript", png = "image/png", jpg = "image/jpeg", svg = "image/svg+xml", md = "text/plain" }
}

resource "azurerm_storage_blob" "demo" {
  for_each               = fileset(local.demo_dir, "**")
  name                   = each.key
  storage_account_name   = azurerm_storage_account.demo.name
  storage_container_name = "$web"
  type                   = "Block"
  source                 = "${local.demo_dir}/${each.key}"
  content_md5            = filemd5("${local.demo_dir}/${each.key}")
  content_type           = lookup(local.mime_types, reverse(split(".", each.key))[0], "application/octet-stream")
  depends_on             = [azurerm_storage_account_static_website.demo]
}
