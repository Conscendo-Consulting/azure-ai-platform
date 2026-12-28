# Operating the sandbox

Use synthetic data only. The local walkthrough creates no cloud resources. The optional Azure path incurs charges until resources are removed.

## Prepare Azure

Use Terraform 1.12.2 and Azure CLI. Sign in with `az login`, select a dedicated subscription with `az account set --subscription <id>` and check the tenant. The deployer needs resource creation rights and permission to assign roles at the target scope. Terraform registers `Microsoft.CognitiveServices`, `Microsoft.ApiManagement`, `Microsoft.OperationalInsights` and `Microsoft.Insights` on the subscription, which needs the `*/register/action` permission that Contributor includes. Without it, have a subscription owner register them first. Run from the repository root in Bash.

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
export TF_VAR_model='{"name":"<model>","version":"<version>","capacity":6}'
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

When moving from 0.2.1, pause automatic assignment. Save the previous policy, model configuration and client revision. Review the Terraform plan with the pinned AzureRM provider and check the new telemetry resources and token budgets. Deploy the policy and client together.

Before resuming, run the [acceptance checks](#acceptance-and-recovery) and [compare model versions](#compare-model-versions) with a compatible baseline. If the contract fails, restore the matching policy and client together and reconcile tickets held for review.

The deployment does not upgrade its model version and stops serving when that version is retired. Track the retirement date, then change `TF_VAR_model`, run the cases and apply a reviewed plan before it.

Only HTTP 200 can produce an automatic route. Caller authentication and grant failures remain 401 and 403. The outbound policy maps backend 401, 403 and statuses 201 through 399 to 502. Other backend errors retain their HTTP status with a sanitized body, including 400 for a blocked prompt and 429 for throttling. A 502 appears as `upstream` with unknown usage. A rejected HTTP 200 response keeps any valid token counts. Keep the ticket in review and inspect the gateway response contract. Do not retry automatically because inference may have completed.

The gateway accepts missing or null invocation fields and an empty tool list. Other values require review, including malformed values such as an empty function object. Deploy the gateway and client together, because the reply is no longer a chat completion.

## Trace a decision

The CLI prints `request=` when it receives a valid `x-request-id` UUID. A timeout can leave you without an ID even if inference started. Look up the response header in Application Insights.

```kusto
requests
| where customDimensions["Response-x-request-id"] == "<request id>"
| project timestamp, resultCode, duration
```

Token metrics arrive under the `support-router` namespace. To split them by dimension, turn on **Custom metrics (Preview)** with dimensions under the Application Insights resource's usage and estimated costs. Terraform does not set this. Logs are kept for 30 days and add ingestion cost.

There are two token budgets. `TF_VAR_tokens_per_caller_per_minute` (default 1,000) limits one caller, and `TF_VAR_tokens_per_minute` (default 6,000) is shared. The limit counts usage after each response, so a caller can pass their budget by one request, at most about 4,500 tokens for the largest ticket. Terraform keeps the shared budget that far above the per-caller one. Concurrent calls can still exceed both, and several busy callers can use up the shared budget. Keep it within the deployment quota, which the example sets with `capacity` 6. Check how many tokens a capacity unit gives for your model. A 429 shows as `throttled`.

The gateway removes known backend headers that describe the deployment or quota. It cannot remove names it does not list, so the sandbox acceptance test fails on any unexpected response header. Add such a header to the outbound policy.

## Compare model versions

Use an isolated sandbox. Set `ROUTER_ORIGIN` and `ROUTER_AUDIENCE` as shown in [Acceptance and recovery](#acceptance-and-recovery) and sign in with the allowed identity. Capture the baseline before changing the model. Read the Terraform output again after applying the candidate plan so that each report describes its own deployment.

```bash
uv run python -m gateway.evaluate --gateway "$ROUTER_ORIGIN" --audience "$ROUTER_AUDIENCE" \
  --deployment "$(terraform -chdir=infra output -json evaluation_metadata)" \
  --output baseline.json

# Change TF_VAR_model, review and apply the plan, then run the candidate.
uv run python -m gateway.evaluate --gateway "$ROUTER_ORIGIN" --audience "$ROUTER_AUDIENCE" \
  --deployment "$(terraform -chdir=infra output -json evaluation_metadata)" \
  --baseline baseline.json --output candidate.json
```

Each live run submits 32 requests with pacing and may incur charges. A lower accuracy, a newly misrouted case, a different wrong destination for an existing error or an incomplete run causes a nonzero exit. Keep baseline and candidate paths distinct. A failed candidate report records the problems for diagnosis and is refused as a baseline. The command checks that the output path is writable before it makes any call, and prints the full report if writing still fails. Protect the baseline in versioned storage and promote a replacement only after review.

To enforce absolute limits, add options such as `--min-accuracy 0.90 --max-wrong-routes 0`. These are examples. Set limits with the support team. Each option is independent and applies even without a baseline. Review category scores and review rate alongside accuracy.

Each report gives `latency_ms` at the 50th and 95th percentile and the slowest call, timed at the client around each request. Pacing delay is excluded. The bundled set is small, so its 95th percentile rests on a few calls.

To compare spend, pass both `--input-price` and `--output-price` per million tokens from your own rate card. `cost.per_correct_decision` divides model token spend by correct decisions, so a cheaper model that sends more tickets to the wrong place can cost more per useful answer. The estimate excludes gateway hours, logs and network charges.

Count the work left for people with `--review-minutes` and `--correction-minutes`, given together. `effort` in the report multiplies the first by every ticket sent to review, including tickets that belong there, and the second by every wrong automatic route. Add `--hourly-rate`, in the same currency as your token prices, to get `cost.total_with_review` and `cost.per_correct_decision_with_review`. These minutes are your assumptions, not measurements. Time real reviews and corrections before relying on a difference between models. The comparison with a baseline does not fail on effort.

The report splits `effort.reviewed` into `model_reviews` and `technical_reviews`. The first counts scored reviews, including ambiguous decisions, unexpected labels, refusals and filters. The second counts unscored fallbacks such as timeouts and authorization failures. Both consume review time. Investigate technical failures before comparing models. The denominator for combined cost remains correct model decisions, excluding subsequent human fixes.

Check `cost.complete` before comparing models. If any call lacks token counts, `cost.complete` is `false` and `cost.calls_without_usage` counts those calls. The total and cost per correct decision then include only reported usage and may understate spend. This flag measures usage coverage separately from scoring completeness.

Use unique case IDs, nonblank categories and tickets, and expected queues of `billing`, `shipping` or `review`. Keep IDs and categories free of sensitive data. Reports store the UTC start time, mode, per-case decisions and reasons, token totals and observed model names. They omit ticket text. The optional Terraform metadata records the configured deployment, model version and a single digest of the policy template including its prompt. It describes the supplied configuration and cannot establish what Azure ran.

Regenerate unversioned baselines. Comparisons require matching modes and the same ordered dataset, including ticket text, labels and categories. JSON key order and formatting can vary. Offline fixture runs only exercise the command. Treat the bundled cases as a smoke test and add reviewed, anonymized examples before a promotion decision.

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
