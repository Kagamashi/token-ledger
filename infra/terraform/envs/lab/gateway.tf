resource "azurerm_api_management" "gateway" {
  name                = "apim-${local.unique_name}"
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  publisher_name      = var.publisher_name
  publisher_email     = var.publisher_email
  sku_name            = var.apim_sku_name

  identity {
    type = "SystemAssigned"
  }

  tags = local.tags
}

resource "azurerm_api_management_backend" "foundry" {
  name                = "foundry"
  resource_group_name = azurerm_resource_group.lab.name
  api_management_name = azurerm_api_management.gateway.name
  protocol            = "http"
  url                 = "${trimsuffix(azurerm_cognitive_account.foundry.endpoint, "/")}/openai/v1"
}

# The Azure OpenAI v1 path (ADR-0011): a caller points its base URL here and names the
# deployment in the request body. The team key goes in the api-key header; the OpenAI SDKs
# send their own key as a bearer token, so they need api-key set as an extra header.
resource "azurerm_api_management_api" "chat" {
  name                  = "chat-completions"
  resource_group_name   = azurerm_resource_group.lab.name
  api_management_name   = azurerm_api_management.gateway.name
  revision              = "1"
  display_name          = "Chat completions"
  path                  = "openai/v1"
  protocols             = ["https"]
  subscription_required = true

  subscription_key_parameter_names {
    header = "api-key"
    query  = "subscription-key"
  }

  import {
    content_format = "openapi+json"
    content_value  = file("${path.module}/openapi/chat-completions.json")
  }
}

resource "azurerm_api_management_api_policy" "chat" {
  api_name            = azurerm_api_management_api.chat.name
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.lab.name

  xml_content = templatefile("${path.module}/policies/api.xml.tftpl", {
    backend_id = azurerm_api_management_backend.foundry.name
  })
}

# One product and one subscription per team (ADR-0004).
resource "azurerm_api_management_product" "team" {
  for_each = var.teams

  product_id            = each.key
  display_name          = each.key
  resource_group_name   = azurerm_resource_group.lab.name
  api_management_name   = azurerm_api_management.gateway.name
  subscription_required = true
  approval_required     = true
  published             = true
}

resource "azurerm_api_management_product_api" "team" {
  for_each = var.teams

  product_id          = azurerm_api_management_product.team[each.key].product_id
  api_name            = azurerm_api_management_api.chat.name
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.lab.name
}

resource "azurerm_api_management_product_policy" "team" {
  for_each = var.teams

  product_id          = azurerm_api_management_product.team[each.key].product_id
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.lab.name

  # format() keeps large numbers out of scientific notation.
  xml_content = templatefile("${path.module}/policies/team.xml.tftpl", {
    team_name           = each.key
    model_name          = azurerm_cognitive_deployment.model.name
    tokens_per_minute   = format("%d", each.value.tokens_per_minute)
    monthly_token_quota = format("%d", each.value.monthly_token_quota)
  })

  # The metric policy needs a logger to send to.
  depends_on = [azurerm_api_management_diagnostic.app_insights]
}

resource "azurerm_api_management_subscription" "team" {
  for_each = var.teams

  # A readable ID instead of a generated one: this is ApimSubscriptionId in the logs.
  subscription_id     = each.key
  display_name        = each.key
  product_id          = azurerm_api_management_product.team[each.key].id
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.lab.name
  state               = "active"
  allow_tracing       = false
}
