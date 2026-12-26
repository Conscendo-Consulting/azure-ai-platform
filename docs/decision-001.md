# 001 · Separate routing decisions from model content

## Context

A model can return a valid-looking label alongside a refusal, an unfinished response or a tool call. Operators need to distinguish throttling from authorization failures without collecting ticket content.

## Decision

The gateway accepts plain UTF-8 text and constructs a bounded request for one deployment. The adapter requires one completed assistant message, no refusal or tool invocation and nonnegative integral usage counts. The application permits two automatic destinations. Otherwise it selects human review.

Only token counts cross into the usage record. Failure categories are fixed by the adapter. Neither rejected labels nor HTTP error bodies belong in the decision.

Check HTTP 200 before interpreting the completion. A plausible label in a partial response cannot establish a finished inference. Check optional invocation fields explicitly so malformed values cannot be mistaken for absent metadata.

## Tradeoffs

Returning a raw model response to every downstream consumer would duplicate validation. Automatic retries could create extra billable requests after timeouts. The sample returns a decision and leaves scheduling and persistence to the calling workflow.

[Architecture overview](../README.md) · [Operations](operations.md)
