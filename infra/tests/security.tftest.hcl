mock_provider "azurerm" {
  override_during = plan
  mock_data "azurerm_client_config" {
    defaults = { tenant_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" }
  }
  mock_resource "azurerm_cognitive_account" {
    defaults = { id = "/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/models" }
  }
  mock_resource "azurerm_api_management" {
    defaults = { identity = { principal_id = "22222222-2222-2222-2222-222222222222" } }
  }
}
variables {
  name            = "csdemo1234"
  audience        = "33333333-3333-3333-3333-333333333333"
  publisher_email = "operations@example.com"
  model           = { name = "example", version = "1", capacity = 1 }
}
run "keyless_model_access" {
  command = plan
  assert {
    condition     = !azurerm_cognitive_account.foundry.local_auth_enabled
    error_message = "The model account must not accept API keys."
  }
  assert {
    condition     = azurerm_role_assignment.invoke.scope == azurerm_cognitive_account.foundry.id && azurerm_role_assignment.invoke.role_definition_name == "Cognitive Services OpenAI User" && azurerm_role_assignment.invoke.principal_id == "22222222-2222-2222-2222-222222222222"
    error_message = "Only the gateway identity may invoke, scoped to the model account."
  }
  assert {
    condition     = one(azurerm_api_management_api.support.protocols) == "https"
    error_message = "The support API must be HTTPS only."
  }
}
run "reject_name" {
  command = plan
  variables { name = "Demo" }
  expect_failures = [var.name]
}
run "reject_audience" {
  command = plan
  variables { audience = "api://tickets" }
  expect_failures = [var.audience]
}

run "model_version_changes_need_review" {
  command = plan

  assert {
    condition     = azurerm_cognitive_deployment.classifier.version_upgrade_option == "NoAutoUpgrade"
    error_message = "The deployed model version must not change without a reviewed plan."
  }
}

run "reject_null_model_version" {
  command = plan
  variables { model = { name = "example", version = null, capacity = 1 } }
  expect_failures = [var.model]
}

run "reject_empty_model_version" {
  command = plan
  variables { model = { name = "example", version = "", capacity = 1 } }
  expect_failures = [var.model]
}

run "reject_blank_model_version" {
  command = plan
  variables { model = { name = "example", version = "  ", capacity = 1 } }
  expect_failures = [var.model]
}

run "telemetry_records_no_content" {
  command = plan

  assert {
    condition = alltrue([
      azurerm_api_management_api_diagnostic.routing.frontend_request[0].body_bytes == 0,
      azurerm_api_management_api_diagnostic.routing.frontend_response[0].body_bytes == 0,
      azurerm_api_management_api_diagnostic.routing.backend_request[0].body_bytes == 0,
      azurerm_api_management_api_diagnostic.routing.backend_response[0].body_bytes == 0,
      azurerm_api_management_api_diagnostic.routing.log_client_ip == false,
    ])
    error_message = "Telemetry must not record ticket text, model output or client addresses."
  }

  assert {
    condition     = azurerm_application_insights.telemetry.local_authentication_enabled == false
    error_message = "Telemetry ingestion must use the gateway identity, not a key."
  }
}

run "reject_token_budget" {
  command = plan
  variables { tokens_per_minute = 0 }
  expect_failures = [var.tokens_per_minute]
}

run "evaluation_identifies_model_and_policy" {
  command = plan

  assert {
    condition = (
      output.evaluation_metadata.name == "ticket-router" &&
      output.evaluation_metadata.model == var.model.name &&
      output.evaluation_metadata.version == var.model.version &&
      output.evaluation_metadata.policy_prompt_sha256 == filesha256("${path.module}/policy.xml.tftpl")
    )
    error_message = "Evaluation metadata must identify the configured deployment, model and policy template."
  }
}

run "one_caller_cannot_take_the_shared_budget" {
  command = plan

  assert {
    condition     = var.tokens_per_minute >= var.tokens_per_caller_per_minute + 4500
    error_message = "Leave room for other callers after one caller's largest request."
  }
}

run "reject_shared_budget_without_headroom" {
  command = plan
  variables {
    tokens_per_minute            = 5000
    tokens_per_caller_per_minute = 1000
  }
  expect_failures = [var.tokens_per_minute]
}
