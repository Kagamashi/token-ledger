variable "location" {
  description = "Azure region. prices/foundry-models.yaml is seeded for Sweden Central; changing this means re-fetching prices."
  type        = string
  default     = "swedencentral"
}

variable "name_prefix" {
  description = "Prefix for resource names. A random suffix is appended where names must be globally unique."
  type        = string
  default     = "token-ledger"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-20 lowercase letters, digits or hyphens, starting with a letter and not ending with a hyphen."
  }
}

variable "apim_sku_name" {
  description = "API Management SKU and unit count, e.g. Developer_1 or BasicV2_1. Bills per hour from creation to deletion (docs/COSTS.md)."
  type        = string
  default     = "Developer_1"

  validation {
    condition     = !startswith(var.apim_sku_name, "Consumption")
    error_message = "The Consumption tier does not support llm-token-limit (ADR-0002)."
  }
}

variable "publisher_name" {
  description = "Publisher name shown by API Management."
  type        = string
  default     = "token-ledger lab"
}

variable "publisher_email" {
  description = "Address API Management sends service notifications to. Override it locally to receive them; do not commit a real address."
  type        = string
  default     = "platform@example.com"
}

variable "model" {
  description = "Model to deploy as Global Standard. The name must have meters in prices/foundry-models.yaml."
  type = object({
    name    = string
    version = string
  })
  default = {
    name    = "gpt-5.4-mini"
    version = "2026-03-17"
  }
}

variable "log_retention_days" {
  description = "Log Analytics retention. A monthly report runs after the month has closed, so it needs at least 62 days to see that month in full."
  type        = number
  default     = 90

  validation {
    condition     = var.log_retention_days >= 62 && var.log_retention_days <= 730
    error_message = "log_retention_days must be between 62 and 730."
  }
}

variable "teams" {
  description = "Teams allowed through the gateway, with their token limits. The key becomes the product ID and the subscription ID, so it is the team name in every log row."
  type = map(object({
    monthly_token_quota = number
    tokens_per_minute   = number
  }))
  default = {
    team-alpha = { monthly_token_quota = 2000000, tokens_per_minute = 20000 }
    team-beta  = { monthly_token_quota = 1000000, tokens_per_minute = 10000 }
    team-gamma = { monthly_token_quota = 500000, tokens_per_minute = 5000 }
  }

  # Names are inserted into policy XML, so the character set is restricted here.
  validation {
    condition     = alltrue([for name in keys(var.teams) : can(regex("^[a-z][a-z0-9-]{1,48}[a-z0-9]$", name))])
    error_message = "Team names must be 3-50 lowercase letters, digits or hyphens, starting with a letter and not ending with a hyphen."
  }

  validation {
    condition = alltrue([
      for team in values(var.teams) :
      team.monthly_token_quota >= 1 && floor(team.monthly_token_quota) == team.monthly_token_quota &&
      team.tokens_per_minute >= 1 && floor(team.tokens_per_minute) == team.tokens_per_minute
    ])
    error_message = "monthly_token_quota and tokens_per_minute must be positive whole numbers."
  }

  # API Management silently drops metric data past 100 values per dimension (ADR-0003).
  validation {
    condition     = length(var.teams) >= 1 && length(var.teams) <= 100
    error_message = "Define between 1 and 100 teams."
  }
}
