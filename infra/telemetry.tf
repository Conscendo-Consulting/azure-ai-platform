# Request metadata and token metrics only. Bodies, headers, query strings and
# client addresses are not recorded.
resource "azurerm_log_analytics_workspace" "telemetry" {
  name                = "${var.name}-logs"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
}

resource "azurerm_application_insights" "telemetry" {
  name                         = "${var.name}-insights"
  location                     = azurerm_resource_group.demo.location
  resource_group_name          = azurerm_resource_group.demo.name
  workspace_id                 = azurerm_log_analytics_workspace.telemetry.id
  application_type             = "web"
  local_authentication_enabled = false
}

resource "azurerm_role_assignment" "telemetry" {
  scope                = azurerm_application_insights.telemetry.id
  principal_id         = azurerm_api_management.gateway.identity[0].principal_id
  role_definition_name = "Monitoring Metrics Publisher"
}

resource "azurerm_api_management_logger" "telemetry" {
  name                = "support-telemetry"
  api_management_name = azurerm_api_management.gateway.name
  resource_group_name = azurerm_resource_group.demo.name

  application_insights {
    connection_string  = azurerm_application_insights.telemetry.connection_string
    identity_client_id = "SystemAssigned"
  }

  depends_on = [azurerm_role_assignment.telemetry]
}

resource "azurerm_api_management_api_diagnostic" "routing" {
  identifier               = "applicationinsights"
  api_name                 = azurerm_api_management_api.support.name
  api_management_name      = azurerm_api_management.gateway.name
  resource_group_name      = azurerm_resource_group.demo.name
  api_management_logger_id = azurerm_api_management_logger.telemetry.id
  sampling_percentage      = 100
  always_log_errors        = true
  log_client_ip            = false
  metrics_enabled          = true
  verbosity                = "information"

  frontend_request {
    body_bytes     = 0
    headers_to_log = []
    data_masking {
      query_params {
        mode  = "Hide"
        value = "*"
      }
    }
  }
  frontend_response {
    body_bytes     = 0
    headers_to_log = ["x-request-id"]
  }
  backend_request {
    body_bytes     = 0
    headers_to_log = []
  }
  backend_response {
    body_bytes     = 0
    headers_to_log = []
  }
}
