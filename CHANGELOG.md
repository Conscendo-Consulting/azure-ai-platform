# Changelog

## Unreleased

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
