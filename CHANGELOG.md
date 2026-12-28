# Changelog

## 0.5.0 · 2026-12-27

- The effort report separates scored model reviews from technical fallbacks such as timeouts.
- The model comparison can count human work. `--review-minutes` and `--correction-minutes` report it in minutes, and `--hourly-rate` adds it to cost per correct decision. Existing report fields and baselines are unchanged.

## 0.4.0 · 2026-12-27

**Comparing models.** Supply both `--input-price` and `--output-price` per million tokens. Check `cost.complete` before comparing spend. Missing usage can understate cost even when all decisions were scored. Existing versioned baselines remain compatible.

- The model comparison reports model token cost per correct decision when both prices are supplied.
- Register the Azure resource providers the deployment needs, which AzureRM 5 no longer does by default.
- Report p50, p95 and maximum request latency without the delay between requests.
- Refresh the architecture diagram and link the walkthrough to related design guidance.
- Enable automatic squash merges for eligible Dependabot patch and minor updates after required checks pass.

## 0.3.0

**Upgrade together.** The gateway and client now exchange a routing decision. Regenerate old evaluation baselines before comparing deployments. [Upgrade and recovery](docs/operations.md#upgrade-and-recovery)

- Remove backend headers that describe the deployment or quota from gateway replies.
- Add a per-caller token budget. The shared budget now defaults to 6,000 tokens per minute and must exceed the per-caller budget by at least 4,500.
- Compile every expression in the gateway policy in tests, including the model request.
- **Client change**. The gateway returns a routing decision instead of a chat completion. Deploy the gateway and client together. The gateway maps backend 401, 403 and 201 through 399 to 502. Other backend errors retain their status and return a bounded error code.
- Enforce the allowed labels in the gateway policy and test that code by compiling it.
- Add a request ID to every gateway reply, Application Insights telemetry without content and token metrics.
- Add a labeled synthetic ticket set and `python -m gateway.evaluate` to compare model versions. Regenerate older baselines with the versioned report format. Comparisons require the same dataset and execution mode. A failed report cannot be a baseline, and an unwritable output path fails before any call.
- Require an explicit nonblank model version. Check missing role and missing scope separately in the Azure sandbox.
- Preserve the filtered reason when a completion omits the message or includes refusal metadata.
- **Client change**. A valid token without the role or scope now returns 403, reported as `authorization`. A missing or invalid token still returns 401.
- **Client change**. A prompt or response blocked by the content filter now has the reason `filtered`.
- Keep token usage on rejected HTTP 200 responses.
- Pin the model version so it changes only through a reviewed plan, and set temperature to 0.
- Added mock-provider Terraform tests for keyless model access, the gateway role scope and HTTPS.

## 0.2.1

- Require HTTP 200 before routing a model response.
- Route malformed tool and function metadata to review even when the label looks valid.

## 0.2.0

- Require a complete assistant response and send refusals, tool requests and malformed responses to review.
- Separate token usage from model text and distinguish operational failure categories.
- Validate the request media type and add opt-in Azure acceptance checks.
- **Client change**. Decision usage contains counts only. Send UTF-8 plain text to the gateway.
