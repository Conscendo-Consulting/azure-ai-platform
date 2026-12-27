variable "publisher_email" {
  type        = string
  description = "Operations address for API Management notifications."
}

variable "audience" {
  type        = string
  description = "Client ID of the single-tenant API registration."
  validation {
    condition     = can(regex("^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$", var.audience))
    error_message = "Supply a lowercase application GUID."
  }
}

variable "tokens_per_minute" {
  description = "Token budget shared by all callers. Match it to the deployment quota."
  type        = number
  default     = 6000
  validation {
    condition     = var.tokens_per_minute >= 100 && floor(var.tokens_per_minute) == var.tokens_per_minute
    error_message = "Use a whole number of at least 100 tokens."
  }
  # The limit counts usage after a response, so one caller can pass their own
  # budget by one request. A 4,096-byte ticket stays under 4,500 tokens.
  validation {
    condition     = var.tokens_per_minute >= var.tokens_per_caller_per_minute + 4500
    error_message = "Keep at least 4500 tokens above the per-caller budget."
  }
}

variable "tokens_per_caller_per_minute" {
  description = "Token budget for one caller."
  type        = number
  default     = 1000
  validation {
    condition     = var.tokens_per_caller_per_minute >= 100 && floor(var.tokens_per_caller_per_minute) == var.tokens_per_caller_per_minute
    error_message = "Use a whole number of at least 100 tokens."
  }
}

variable "model" {
  description = "A pinned OpenAI chat model supporting temperature 0 and max_completion_tokens."
  type = object({
    name     = string
    version  = string
    capacity = number
  })
  nullable = false
  validation {
    condition     = try(trimspace(var.model.version) != "", false)
    error_message = "Specify a nonblank model version for the deployment."
  }
}

resource "azurerm_cognitive_account" "foundry" {
  name                  = "${var.name}-models"
  resource_group_name   = azurerm_resource_group.demo.name
  location              = azurerm_resource_group.demo.location
  kind                  = "AIServices"
  sku_name              = "S0"
  custom_subdomain_name = "${var.name}-models"
  local_auth_enabled    = false
  identity {
    type = "SystemAssigned"
  }
}

resource "azurerm_cognitive_deployment" "classifier" {
  name                 = "ticket-router"
  cognitive_account_id = azurerm_cognitive_account.foundry.id
  # A new model version is a routing change. Apply it through a reviewed plan.
  version_upgrade_option = "NoAutoUpgrade"
  model {
    format  = "OpenAI"
    name    = var.model.name
    version = var.model.version
  }
  sku {
    name     = "GlobalStandard"
    capacity = var.model.capacity
  }
}

resource "azurerm_api_management" "gateway" {
  name                = "${var.name}-gateway"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  publisher_name      = "Support sandbox"
  publisher_email     = var.publisher_email
  sku_name            = "Developer_1"
  identity {
    type = "SystemAssigned"
  }
}

resource "azurerm_role_assignment" "invoke" {
  scope                = azurerm_cognitive_account.foundry.id
  principal_id         = azurerm_api_management.gateway.identity[0].principal_id
  role_definition_name = "Cognitive Services OpenAI User"
}

resource "azurerm_api_management_api" "support" {
  name                  = "support"
  display_name          = "Support routing"
  api_management_name   = azurerm_api_management.gateway.name
  resource_group_name   = azurerm_resource_group.demo.name
  revision              = "1"
  protocols             = ["https"]
  path                  = "support"
  subscription_required = false
}

resource "azurerm_api_management_api_policy" "routing" {
  api_name            = azurerm_api_management_api.support.name
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.demo.name
  xml_content = templatefile("${path.module}/policy.xml.tftpl", {
    tenant     = data.azurerm_client_config.current.tenant_id
    audience   = var.audience
    host       = azurerm_cognitive_account.foundry.custom_subdomain_name
    deployment = azurerm_cognitive_deployment.classifier.name

    tokens_per_minute            = var.tokens_per_minute
    tokens_per_caller_per_minute = var.tokens_per_caller_per_minute
  })
  depends_on = [azurerm_api_management_api_diagnostic.routing]
}

resource "azurerm_api_management_api_operation" "route" {
  operation_id        = "route"
  api_name            = azurerm_api_management_api.support.name
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.demo.name
  display_name        = "Route a support ticket"
  method              = "POST"
  url_template        = "/route"
  depends_on          = [azurerm_api_management_api_policy.routing, azurerm_role_assignment.invoke]
}

output "gateway" {
  value = azurerm_api_management.gateway.gateway_url
}

output "evaluation_metadata" {
  description = "Configured deployment and revision of the policy template containing the system prompt."
  value = {
    name                 = azurerm_cognitive_deployment.classifier.name
    model                = var.model.name
    version              = var.model.version
    policy_prompt_sha256 = filesha256("${path.module}/policy.xml.tftpl")
  }
}
