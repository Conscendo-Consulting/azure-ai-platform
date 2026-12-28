![conscendo](docs/conscendo.png)

# A governed model gateway for support tickets

[![Verify](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/verify.yml/badge.svg)](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/verify.yml) [![Terraform](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/infra.yml/badge.svg)](https://github.com/Conscendo-Consulting/azure-ai-platform/actions/workflows/infra.yml)

A support team wants to route delivery and invoice questions without giving every application a model key. The application sends one ticket. Azure API Management verifies the caller and builds a fixed request to a Microsoft Foundry model deployment. The gateway returns a routing decision. The application can assign a ticket to billing or shipping, or leave it for human review.

This is a single-workload platform example. The local run uses deterministic fixtures. The optional Azure path invokes a real model.

## At a glance

| | |
|---|---|
| **Decision** | Put the model behind a gateway that checks the caller and returns only an allowed routing decision, never model text. |
| **Tradeoff** | Label rules live in gateway policy, which is harder to test than application code. |
| **How to check it** | Run the offline walkthrough and tests below, then [compare model versions](docs/operations.md#compare-model-versions) in a sandbox. |
| **Left out** | Ticket storage, queues, retries, private networking and a production API Management tier. |
| **Status** | An illustrative example with synthetic data, not client work. CI tests run offline and against mocks and do not deploy to Azure. |

[A model gateway on Azure API Management](https://conscendoconsulting.com/insights/azure-apim-model-gateway/) is the reference architecture for this sample.

![Separate routing decisions from model content](docs/architecture.svg)

<details>
<summary>Follow the workflow step by step</summary>

```mermaid
flowchart TD
    accTitle: Support ticket routing
    accDescr: API Management checks the caller and the model response. Only billing and shipping qualify for automatic assignment.
    A[Support application] -->|Delegated bearer token and text| B[API Management]
    B --> C{Scope, role and limits}
    C -->|Allowed| D[Fixed prompt and model]
    D -->|Managed identity| E[Foundry deployment]
    E --> F{Gateway validates response}
    C -->|Denied| G[Human review]
    F -->|Unknown or incomplete| G
    F -->|Allowed label| H[Billing or shipping]
    classDef default fill:#f2f5f8,stroke:#65798e,color:#10243d
    classDef focus fill:#10243d,stroke:#ff7900,stroke-width:2px,color:#ffffff
    classDef result fill:#ffffff,stroke:#b44b00,stroke-width:2px,color:#10243d
    class C,F focus
    class H result
```

</details>

**Upgrading from a version before 0.3.0?** Deploy the gateway policy and client together. The response format has changed. [Upgrade and recovery](docs/operations.md#upgrade-and-recovery)

## Run locally

Use Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked
uv run python -m gateway
uv run python -m pytest -q
```

Running the gateway policy tests also needs the [.NET SDK](https://dotnet.microsoft.com/download) 8 or later. They are skipped without it.

The offline command prints three decisions.

```text
1: shipping (accepted), tokens=42
2: billing (accepted), tokens=43
3: review (ambiguous), tokens=36
```

The calling application must store tickets and act on the decisions. The sample does not create queues. Counts in fixture mode are invented for the walkthrough. These three cases exercise the contract. They cannot measure model quality.

| Boundary | Contract |
| --- | --- |
| Caller | POST /support/route with text/plain, nonblank UTF-8 up to 4,096 bytes |
| Gateway | Single tenant, delegated scope and app role, ten requests per subject per minute |
| Model | Chat Completions, one pinned model version, temperature 0, 32 completion tokens |
| Gateway reply | Queue, reason, token usage and model name, plus an `x-request-id` header. Never model text |
| Budget | 1,000 tokens per minute for one caller and 6,000 shared, both adjustable |
| Application | Accepts only that reply shape and its allowed queue and reason pairs |

## Architecture decisions

**01 · Separate identities.** [Terraform](infra/main.tf) grants model invocation to the gateway identity. [The inbound policy](infra/policy.xml.tftpl) checks the caller, drops query parameters and API keys and constructs a fresh JSON request. The application never needs a Foundry secret.

**02 · Keep decisions in code.** [The outbound policy](infra/policy.xml.tftpl) turns model output into a closed decision, so no caller can receive an unexpected label. [Routing](gateway/routing.py) accepts a callable. The [HTTP adapter](gateway/client.py) handles credentials, timeouts and replies outside the contract. Unexpected or truncated output goes to review. A plausible but wrong allowed label is still possible. Never let this classifier grant refunds or perform privileged actions.

**03 · Bound costs and ambiguity.** One model call per request. After a timeout the upstream may already have billed the call. Surface unknown usage and keep the ticket available for review. A completed call that goes to review keeps its token counts. No automatic retries or second model are hidden in the sample.

**04 · Trace without content.** [Telemetry](infra/telemetry.tf) records request metadata and token metrics through the gateway identity. Ticket text, model output, query strings and client addresses are not recorded.

## Measure routing before changing the model

```bash
uv run python -m gateway.evaluate
```

The [labeled set](evals/tickets.jsonl) holds synthetic clear, ambiguous, out of scope and hostile tickets. Offline this runs the keyword fixture, which exercises the command and says nothing about a model. Save a gateway report as the baseline for the next model version. The comparison checks the dataset and execution mode, flags new or changed wrong destinations and supports optional accuracy and routing limits. It also reports slow-request times and, with your token prices, model cost per correct decision. With the minutes you expect a person to spend on each review and each wrong route, it counts that work too, because it usually costs far more than the tokens. See [comparing model versions](docs/operations.md#compare-model-versions).

### When a lower token bill costs more

Suppose 100 synthetic tickets each have a known automatic destination. A review takes three minutes, a correction takes ten and staff time costs $60 per hour. Both models report complete token usage.

| Model | Tokens billed (USD) | Reviews | Wrong routes | Correct decisions | Staff time | Total cost | Cost per correct decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | $1 | 10 | 5 | 85 | 80 min | $81 | $0.95 |
| B | $4 | 4 | 1 | 95 | 22 min | $26 | $0.27 |

Model B costs $3 more in tokens and saves 58 minutes of work. These figures illustrate the calculation. Use your own measured times with `--review-minutes`, `--correction-minutes` and `--hourly-rate` alongside both token prices. Check `effort.technical_reviews` before attributing extra work to a model.

## From conscendo

- [AI Infrastructure & Model Hosting](https://conscendoconsulting.com/services/model-hosting/) covers testing slow requests and cost per successful task before a release. The [comparison](docs/operations.md#compare-model-versions) here reports both for a small labeled set.
- [API Management](https://conscendoconsulting.com/services/api-management/) and [AI application security](https://conscendoconsulting.com/services/ai-security/) cover the gateway and the permission checks.

## Further reading

[Decision record](docs/decision-001.md) · [Threat model](docs/threat-model.md) · [GitHub releases](https://github.com/Conscendo-Consulting/azure-ai-platform/releases) · [Changelog](CHANGELOG.md) · [Security policy](SECURITY.md) · [MIT and asset terms](NOTICE.md)

[Deploy, operate and tear down](docs/operations.md) · [Engineering guide](AGENTS.md) · [conscendo](https://conscendoconsulting.com/)
