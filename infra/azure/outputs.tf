output "app_url" {
  value = local.public_url
}

output "wall_url" {
  value = "${local.public_url}/wall"
}

output "demo_site_url" {
  value = local.demo_url
}

output "resource_group" {
  value = azurerm_resource_group.main.name
}

output "registry" {
  value = azurerm_container_registry.main.login_server
}

output "registry_name" {
  value = azurerm_container_registry.main.name
}

output "storage_account" {
  value = azurerm_storage_account.main.name
}

output "dashboard_url" {
  value = "https://portal.azure.com/#@${data.azurerm_client_config.me.tenant_id}/resource${azurerm_application_insights_workbook.dashboard.id}/workbook"
}

output "app_insights_url" {
  value = "https://portal.azure.com/#@${data.azurerm_client_config.me.tenant_id}/resource${azurerm_application_insights.main.id}/overview"
}

output "loadtest_token" {
  value     = random_password.loadtest.result
  sensitive = true
}

output "image_tag" {
  description = "The deployed image tag. Pass it back (-var image_tag=...) when applying without rebuilding."
  value       = var.image_tag
}
