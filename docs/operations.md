# Operating the sandbox

Use synthetic data only. The local walkthrough creates no cloud resources. The optional Azure path incurs charges until resources are removed.

## Prepare Azure

Use Terraform 1.12.2 and Azure CLI. Sign in with `az login`, select a dedicated subscription with `az account set --subscription <id>` and check the tenant. The deployer needs resource creation rights and permission to assign roles at the target scope. Run from the repository root in Bash.

```bash
export ARM_SUBSCRIPTION_ID=$(az account show --query id -o tsv)
export TF_VAR_name=csdemo$RANDOM$RANDOM
terraform -chdir=infra init -lockfile=readonly
terraform -chdir=infra validate
```

The API Management Developer instance incurs a fixed charge while provisioned. GlobalStandard can process requests outside the deployment region. Use only the supplied synthetic cases.

Create a single-tenant Entra API registration with v2 access tokens, Application ID URI `api://<client-id>`, delegated scope `Tickets.Route` and user role `Ticket.Router`. Assign the test user and authorize the Azure CLI client for that delegated scope in the sandbox. Sign in again after grants change. The CLI requests the API's default delegated permissions.

Select an available OpenAI chat deployment with GlobalStandard quota, system messages, `temperature: 0` and `max_completion_tokens` support. Supply an explicit version from the regional catalog. Terraform rejects null, empty and whitespace-only versions. Use a non-reasoning model that can finish within 32 tokens. Replace the model fields with values from the target region.

```bash
export TF_VAR_audience='<API client GUID>'
export TF_VAR_publisher_email='<operations address>'
export TF_VAR_model='{"name":"<model>","version":"<version>","capacity":1}'
terraform -chdir=infra plan -out=sandbox.tfplan
# Review the plan and subscription before applying.
terraform -chdir=infra apply sandbox.tfplan
uv run python -m gateway --gateway "$(terraform -chdir=infra output -raw gateway)" --audience "$TF_VAR_audience"
```

## Acceptance and recovery

Use an isolated test identity and a fresh rate window. Wait at least 60 seconds after the walkthrough and avoid concurrent traffic. The allowed test makes one inference and exercises rejection and throttling. Run the suite separately for each identity below. Sign in again after changing grants to obtain a fresh token.

```bash
export ROUTER_ORIGIN="$(terraform -chdir=infra output -raw gateway)"
export ROUTER_AUDIENCE="$TF_VAR_audience"
export ROUTER_ACCESS=allowed
uv run --locked python -m pytest -q acceptance
```

| `ROUTER_ACCESS` | Required sandbox token | Expected result |
| --- | --- | --- |
| `allowed` | Both `Ticket.Router` and `Tickets.Route` | Successful classification and enforced limits |
| `missing-role` | `Tickets.Route` without `Ticket.Router` | Gateway returns 403 with `Missing grant` |
| `missing-scope` | `Ticket.Router` with a different delegated scope and no `Tickets.Route` | Gateway returns 403 with `Missing grant` |

For the missing-scope case, expose an unrelated delegated scope on the same sandbox API and grant the CLI only that scope for the test identity. Use a separate sandbox registration or isolated consent configuration if the CLI already has tenant-wide consent for `Tickets.Route`. Keep the audience aligned with the deployed policy. The previous `denied` value remains an alias for `missing-role`.

The harness checks the token's grant combination locally to catch misconfigured tests. API Management validates the token. Denied probes send blank text, so a missed grant check should result in a 400 before inference. A generic backend 403 fails the test.

The offline suite skips these checks without an origin. Review `authentication` (401) against sign-in, audience and issuer, and `authorization` (403) against the role and scope. Keep `filtered` in human review and check the content filter configuration if it recurs. Review `throttled` against quota, and `timeout`, `transport` or `upstream` against service health. Keep `refused`, `invalid response` and `unexpected label` in human review. A `request rejected` result calls for checking the request contract.

1. Verify that a request without a token fails before inference. Repeat with each denied identity. Check issuer, audience, consent and assignment if an authorized call fails.
2. Run the three cases and inspect route, reason and token usage. Confirm managed identity access after RBAC propagation. Check [gateway authentication](https://learn.microsoft.com/azure/api-management/api-management-authenticate-authorize-azure-openai) for backend failures.
3. Test oversized input and throttling with synthetic requests. A 429 means defer work to the review queue. Avoid retry storms. Check model quota and gateway counters separately.
4. On a routing regression pause automatic assignment, revert the policy or deployment via a reviewed plan, rerun the cases and reconcile prior decisions. Never treat a Terraform validation result as proof that Azure executed the policy.

## Upgrade and recovery

The deployment does not upgrade its model version and stops serving when that version is retired. Track the retirement date, then change `TF_VAR_model`, run the cases and apply a reviewed plan before it.

Only HTTP 200 can produce an automatic route. The gateway turns an accepted or partial backend response (202 or 206) into 502, which shows as `upstream` with unknown usage. A rejected HTTP 200 response keeps any valid token counts. Keep the ticket in review and inspect the gateway response contract. Do not retry automatically because inference may have completed.

The gateway accepts missing or null invocation fields and an empty tool list. Other values require review, including malformed values such as an empty function object. Deploy the gateway and client together, because the reply is no longer a chat completion.

## Trace a decision

Each decision that reached the gateway has a `request_id`, printed by the command. Application Insights keeps the response header, so find the request with:

```kusto
requests
| where customDimensions["Response-x-request-id"] == "<request id>"
| project timestamp, resultCode, duration
```

Token metrics arrive under the `support-router` namespace. To split them by dimension, turn on **Custom metrics (Preview)** with dimensions under the Application Insights resource's usage and estimated costs. Terraform does not set this. Logs are kept for 30 days and add ingestion cost.

The token budget is `TF_VAR_tokens_per_minute`, shared by all callers. Keep it within the deployment quota. It counts usage after each response, so concurrent calls can briefly exceed it. A 429 shows as `throttled`.

## Compare model versions

```bash
uv run python -m gateway.evaluate --gateway "$ROUTER_ORIGIN" --audience "$ROUTER_AUDIENCE" --output baseline.json
# Change TF_VAR_model, review the plan, apply, then:
uv run python -m gateway.evaluate --gateway "$ROUTER_ORIGIN" --audience "$ROUTER_AUDIENCE" --baseline baseline.json
```

A run makes 32 billed calls and takes a few minutes, pacing itself under the request limit. It fails on lower accuracy, any new wrong automatic route or an incomplete run. Read `by_category` and `review_rate` too, since sending everything to review never routes wrongly and still helps nobody. Thirty-two cases are a smoke test. Add reviewed, anonymized cases that match your traffic before using the result to promote a model.

## What changes in production?

| Azure Well-Architected pillar | Operational design |
| --- | --- |
| Reliability | Replace the Developer tier, test regional failures and hold tickets durably until assignment succeeds. |
| Security | Isolate endpoints, restrict model RBAC, redact logs and test prompt manipulation. A malicious ticket can still influence classification. |
| Operational excellence | Track review rate, human overrides, latency and usage by revision. Require a labeled evaluation set and review thresholds before promotion. |
| Performance efficiency | Load test with realistic lengths. Compare p95 latency with the 12-second gateway and 15-second client timeouts. |
| Cost optimization | For 10,000 requests averaging 120 input and 4 output tokens, price 1.2 million input and 40,000 output tokens plus gateway hours, logs and network. Reconcile unknown usage against provider metrics. |

## Clean up

In the same shell and checkout, run `terraform -chdir=infra destroy`, inspect the resource group names, confirm removal and verify the group is gone. Remove any separately created registrations, grants or images. Retain state until cleanup succeeds. Treat state and saved plans as sensitive. Use encrypted remote state with restricted access and locking before sharing an environment.
