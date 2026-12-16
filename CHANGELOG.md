# Changelog

## 0.2.0

- Require a complete assistant response and send refusals, tool requests and malformed responses to review.
- Separate token usage from model text and distinguish operational failure categories.
- Validate the request media type and add opt-in Azure acceptance checks.
- **Client change**. Decision usage contains counts only. Send UTF-8 plain text to the gateway.
