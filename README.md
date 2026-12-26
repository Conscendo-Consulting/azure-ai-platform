![conscendo](docs/conscendo.png)

# A governed model gateway for support tickets

[![Verify](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/verify.yml/badge.svg)](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/verify.yml) [![Terraform](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/infra.yml/badge.svg)](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/infra.yml)

A support team wants to route delivery and invoice questions without giving every application a model key. The application sends one ticket. Azure API Management verifies the caller and builds a fixed request to a Microsoft Foundry model deployment. Only two labels can leave the review queue.

This is a single-workload platform example. The local run uses deterministic fixtures. The optional Azure path invokes a real model.

![Separate routing decisions from model content](docs/architecture.svg)

<details>
<summary>Follow the workflow step by step</summary>

```mermaid
flowchart TD
    A[Support application] -->|Delegated bearer token and text| B[API Management]
    B --> C{Scope, role and limits}
    C -->|Allowed| D[Fixed prompt and model]
    D -->|Managed identity| E[Foundry deployment]
    E --> F{Application validates response}
    C -->|Denied| G[Human review]
    F -->|Unknown or incomplete| G
    F -->|Allowed label| H[Billing or shipping]
```

</details>

## Run locally

Use Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked
uv run python -m gateway
uv run python -m pytest -q
```

Expect shipping, billing and review in that order. Counts in fixture mode are invented for the walkthrough. These three cases exercise the contract. They cannot measure model quality.

| Boundary | Contract |
| --- | --- |
| Caller | POST /support/route with text/plain, nonblank UTF-8 up to 4,096 bytes |
| Gateway | Single tenant, delegated scope and app role, ten requests per subject per minute |
| Model | Chat Completions, one pinned model version, temperature 0, 32 completion tokens |
| Application | One complete choice, valid usage and an exact allowed label after trimming |

## Architecture decisions

**01 · Separate identities.** [Terraform](infra/main.tf) grants model invocation to the gateway identity. [The inbound policy](infra/policy.xml.tftpl) checks the caller, drops query parameters and API keys and constructs a fresh JSON request. The application never needs a Foundry secret.

**02 · Keep decisions in code.** [Routing](gateway/routing.py) accepts a callable. The [HTTP adapter](gateway/client.py) handles credentials, timeouts and malformed responses. Unexpected or truncated output goes to review. A plausible but wrong allowed label is still possible. Never let this classifier grant refunds or perform privileged actions.

**03 · Bound costs and ambiguity.** One model call per request. After a timeout the upstream may already have billed the call. Surface unknown usage and keep the ticket available for review. A completed call that goes to review keeps its token counts. No automatic retries or second model are hidden in the sample.

## Further reading

[Decision record](docs/decision-001.md) · [Threat model](docs/threat-model.md) · [Release notes](CHANGELOG.md) · [MIT and asset terms](NOTICE.md)

[Deploy, operate and tear down](docs/operations.md) · [Engineering guide](AGENTS.md) · [conscendo](https://conscendoconsulting.com/)
