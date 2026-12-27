# 001 · Separate routing decisions from model content

## Context

A model can return a valid-looking label alongside a refusal, an unfinished response or a tool call. Operators need to distinguish throttling from authorization failures without collecting ticket content.

## Decision

The gateway accepts plain UTF-8 text and constructs a bounded request for one deployment. The outbound policy checks the assistant message, finish reason, refusal and tool metadata before allowing an automatic route. The Python adapter validates the queue and reason together and requires nonnegative integer token counts for accepted and ambiguous decisions. The application permits two automatic destinations. Otherwise it selects human review.

Only token counts cross into the usage record, including for a completed call whose answer is rejected, since it was still billed. Failure categories are fixed by the adapter. Neither rejected labels nor HTTP error bodies belong in the decision.

Check HTTP 200 before interpreting the completion. For a single choice, an explicit `content_filter` finish reason takes precedence over a missing message or refusal metadata. Keep the ticket in review and retain valid usage. A plausible label in a partial response cannot establish a finished inference. Check optional invocation fields explicitly so malformed values cannot be mistaken for absent metadata.

Check the token twice. The first policy returns 401 for a bad token and the second returns 403 for a missing role or scope, so an operator can tell sign-in from a grant.

Pin the model version with no automatic upgrade. A new version can change routing, so it goes through the same review as code. Temperature 0 reduces variation between runs but does not guarantee the same answer.

The gateway owns the label rules. It replaces every model response with a queue, a reason, token counts and a model name, so a second application cannot skip the checks. Backend error bodies are reduced to a code, and a failure of the gateway's own backend access returns 502. The client still rejects replies outside that contract.

Telemetry carries a request ID, never content. A shared token budget sits beside the per-user request limit, because many users within their own limits can still exhaust the deployment. Each caller also has a smaller token budget, to reduce the chance that one caller exhausts the shared budget. Concurrent requests can still exceed the limits. Known backend headers are removed by name. Building a fresh response would drop every header, but might end the pipeline before token usage is counted, and that cannot be checked offline.

A comparison uses a fingerprint of the ordered cases and checks the run mode before making calls. Compare wrong destinations by case ID and queue so a move from one wrong queue to another remains visible. Record the configured deployment separately from observed model names. Protect reports against modification in the release process. The dataset digest checks comparability. It cannot authenticate the report.

## Tradeoffs

Label rules in policy expressions are harder to test than Python. A harness compiles and runs them with stand-ins for the gateway context, which cannot show that API Management accepts the policy.

A pinned deployment stops serving when Azure retires its version. Someone has to watch retirement dates and move in time.

Returning a raw model response to every downstream consumer would duplicate validation. Automatic retries could create extra billable requests after timeouts. The sample returns a decision and leaves scheduling and persistence to the calling workflow.

[Architecture overview](../README.md) · [Operations](operations.md)
