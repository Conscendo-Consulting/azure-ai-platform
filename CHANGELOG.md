# Changelog

## Unreleased

- Added mock-provider Terraform tests for keyless model access, the gateway role scope and HTTPS.

## 0.2.1

- Require HTTP 200 before routing a model response.
- Route malformed tool and function metadata to review even when the label looks valid.

## 0.2.0

- Require a complete assistant response and send refusals, tool requests and malformed responses to review.
- Separate token usage from model text and distinguish operational failure categories.
- Validate the request media type and add opt-in Azure acceptance checks.
- **Client change**. Decision usage contains counts only. Send UTF-8 plain text to the gateway.
