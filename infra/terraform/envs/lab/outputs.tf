output "gateway_base_url" {
  description = "Base URL to give to an OpenAI SDK."
  value       = "${azurerm_api_management.gateway.gateway_url}/${azurerm_api_management_api.chat.path}/"
}

output "deployment_name" {
  description = "Deployment name callers send as the model in the request body."
  value       = azurerm_cognitive_deployment.model.name
}

output "log_analytics_workspace_id" {
  description = "Workspace (customer) ID the chargeback CLI will query in M3."
  value       = azurerm_log_analytics_workspace.logs.workspace_id
}

output "team_subscription_keys" {
  description = "Gateway key per team, sent in the api-key header."
  value       = { for name, subscription in azurerm_api_management_subscription.team : name => subscription.primary_key }
  sensitive   = true
}
