resource "azurerm_log_analytics_workspace" "logs" {
  name                = "log-${local.name}"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  sku                 = "PerGB2018"
  retention_in_days   = var.log_retention_days
  tags                = local.tags
}

# --- Logs: the chargeback source of truth (ADR-0003) -------------------------------

resource "azurerm_monitor_diagnostic_setting" "gateway" {
  name                       = "chargeback"
  target_resource_id         = azurerm_api_management.gateway.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id

  # Resource-specific tables. Without this, rows go to AzureDiagnostics and the
  # ApiManagementGateway* tables that every query reads stay empty.
  log_analytics_destination_type = "Dedicated"

  # Who called: ApiManagementGatewayLogs.
  enabled_log {
    category = "GatewayLogs"
  }

  # How many tokens: ApiManagementGatewayLlmLog.
  enabled_log {
    category = "GatewayLlmLogs"
  }
}

# Adds the x-app-id header to ApiManagementGatewayLogs.RequestHeaders. Bodies stay
# unlogged: chargeback needs counts, not prompts (ADR-0008).
#
# This is service-level because azurerm_api_management_api_diagnostic rejects the
# azuremonitor identifier, and it uses the gateway's built-in logger because
# azurerm_api_management_logger cannot create one of that type (ADR-0009).
resource "azurerm_api_management_diagnostic" "azure_monitor" {
  identifier               = "azuremonitor"
  resource_group_name      = azurerm_resource_group.lab.name
  api_management_name      = azurerm_api_management.gateway.name
  api_management_logger_id = "${azurerm_api_management.gateway.id}/loggers/azuremonitor"

  # Every request has to be billed, so never sample this path.
  sampling_percentage = 100
  always_log_errors   = true
  verbosity           = "information"
  log_client_ip       = false

  frontend_request {
    body_bytes     = 0
    headers_to_log = ["x-app-id"]
  }

  depends_on = [azurerm_monitor_diagnostic_setting.gateway]
}

# --- Metrics: dashboard and alerting only ------------------------------------------

resource "azurerm_application_insights" "metrics" {
  name                = "appi-${local.name}"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  workspace_id        = azurerm_log_analytics_workspace.logs.id
  application_type    = "web"

  # The gateway writes with its managed identity, so key-based ingestion is off.
  local_authentication_enabled = false

  tags = local.tags
}

resource "azurerm_role_assignment" "gateway_writes_metrics" {
  scope                = azurerm_application_insights.metrics.id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = azurerm_api_management.gateway.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_api_management_logger" "app_insights" {
  name                = "app-insights"
  resource_group_name = azurerm_resource_group.lab.name
  api_management_name = azurerm_api_management.gateway.name
  resource_id         = azurerm_application_insights.metrics.id

  application_insights {
    connection_string  = azurerm_application_insights.metrics.connection_string
    identity_client_id = "SystemAssigned"
  }

  depends_on = [azurerm_role_assignment.gateway_writes_metrics]
}

resource "azurerm_api_management_diagnostic" "app_insights" {
  identifier               = "applicationinsights"
  resource_group_name      = azurerm_resource_group.lab.name
  api_management_name      = azurerm_api_management.gateway.name
  api_management_logger_id = azurerm_api_management_logger.app_insights.id

  # Without this, llm-emit-token-metric emits nothing (ADR-0008).
  metrics_enabled = true

  sampling_percentage       = 100
  always_log_errors         = true
  verbosity                 = "information"
  log_client_ip             = false
  http_correlation_protocol = "W3C"
}
