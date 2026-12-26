import argparse
import re
from collections.abc import Callable
from functools import partial
from uuid import UUID

import httpx
from azure.identity import AzureCliCredential

from .client import classify
from .routing import Completion, route

ORIGIN = r"https://[a-z0-9-]+\.azure-api\.net"

CASES = [
    ("My parcel arrived a week late.", "shipping"),
    ("The invoice lists the same charge twice.", "billing"),
    ("Please help.", "review"),
]


def fixture(ticket: str) -> Completion:
    """Exercise routing without a hosted model. Counts are synthetic."""
    if "parcel" in ticket:
        return Completion("shipping", 40, 2)
    if "invoice" in ticket:
        return Completion("billing", 41, 2)
    return Completion("review", 35, 1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway")
    parser.add_argument("--audience", type=UUID)
    args = parser.parse_args()
    if bool(args.gateway) != bool(args.audience):
        parser.error("Provide both --gateway and --audience for Azure")
    if args.gateway is not None and not re.fullmatch(ORIGIN, args.gateway):
        parser.error("Expected a public Azure API Management origin")

    if not args.gateway:
        print("Offline fixture with synthetic usage")
        evaluate(fixture)
        return

    credential = AzureCliCredential()

    def token() -> str:
        return credential.get_token(f"api://{args.audience}/.default").token

    print("Azure gateway")
    with httpx.Client(base_url=args.gateway, timeout=15) as client:
        evaluate(partial(classify, client, token))


def evaluate(complete: Callable[[str], Completion]) -> None:
    failed = False
    for number, (ticket, expected) in enumerate(CASES, 1):
        result = route(ticket, complete)
        usage = result.usage
        tokens = usage.prompt_tokens + usage.completion_tokens if usage else "unknown"
        trace = f", request={result.request_id}" if result.request_id else ""
        print(f"{number}: {result.queue} ({result.reason}), tokens={tokens}{trace}")
        failed |= result.queue != expected or result.reason not in {
            "accepted",
            "ambiguous",
        }
    if failed:
        raise SystemExit("Routing checks failed. Leave affected tickets in review.")


if __name__ == "__main__":
    main()
