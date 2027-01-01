resource "azurerm_cognitive_account" "foundry" {
  name                = "aif-${local.unique_name}"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  kind                = "AIServices"
  sku_name            = "S0"

  # Entra ID authentication needs a custom subdomain.
  custom_subdomain_name = "aif-${local.unique_name}"

  # No model keys: the gateway's managed identity is the only way in, so nobody can
  # bypass the limits and the metering with a copied key.
  local_auth_enabled = false

  tags = local.tags
}

resource "azurerm_cognitive_deployment" "model" {
  # Named after the model, because callers and the Model metric dimension use this name.
  name                 = var.model.name
  cognitive_account_id = azurerm_cognitive_account.foundry.id

  # A silent model upgrade would be costed with the wrong price table.
  version_upgrade_option = "NoAutoUpgrade"

  model {
    format  = "OpenAI"
    name    = var.model.name
    version = var.model.version
  }

  sku {
    name     = "GlobalStandard"
    capacity = local.model_capacity
  }
}

resource "azurerm_role_assignment" "gateway_calls_model" {
  scope                = azurerm_cognitive_account.foundry.id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_api_management.gateway.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}
