resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

locals {
  name        = "${var.name_prefix}-lab"
  unique_name = "${local.name}-${random_string.suffix.result}"

  # The deployment limit is one bucket shared by every team. Sizing it to the sum of
  # the team limits keeps one team from starving the others. Unit: thousands of
  # tokens per minute. Global Standard bills per token, so capacity itself is free.
  model_capacity = ceil(sum([for team in values(var.teams) : team.tokens_per_minute]) / 1000)

  tags = {
    project     = "token-ledger"
    environment = "lab"
    managed-by  = "terraform"
  }
}

# Everything lives in one group, so teardown is one action.
resource "azurerm_resource_group" "lab" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}
