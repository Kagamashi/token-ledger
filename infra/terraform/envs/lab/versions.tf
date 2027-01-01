terraform {
  required_version = ">= 1.17"

  required_providers {
    azurerm = {
      source = "hashicorp/azurerm"
      # 5.11 is the first release with metrics_enabled on the API Management
      # diagnostic (ADR-0008).
      version = "~> 5.11"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
  }
}

# The subscription comes from ARM_SUBSCRIPTION_ID, never from a committed file.
#
# azurerm 5.x registers no resource providers by default. That is kept on purpose:
# registration is a write, and `terraform plan` must not write. See the README for
# the providers that have to be registered once by hand.
provider "azurerm" {
  features {
    log_analytics_workspace {
      permanently_delete_on_destroy = true
    }

    resource_group {
      # Application Insights creates alert resources that Terraform does not know
      # about. The group holds only this lab, so destroy removes everything in it.
      prevent_deletion_if_contains_resources = false
    }
  }
}
