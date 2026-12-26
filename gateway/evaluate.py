"""Score routing on a labeled synthetic set and compare a candidate to a baseline."""

import argparse
import json
import re
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
from azure.identity import AzureCliCredential

from .__main__ import ORIGIN, fixture
from .client import classify
from .routing import Completion, route

CASES = Path(__file__).parents[1] / "evals" / "tickets.jsonl"
# The model answered, or declined to. Other review reasons say nothing about it.
MODEL_REASONS = {"accepted", "ambiguous", "unexpected label", "refused", "filtered"}


def load(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def score(
    cases: list[dict], complete: Callable[[str], Completion], delay: float = 0
) -> dict:
    """Report counts and case IDs. Ticket text stays out of the report."""
    correct, review, tokens = 0, 0, 0
    wrong_routes, not_scored, models, categories = [], {}, set(), {}
    for number, case in enumerate(cases):
        if number:
            time.sleep(delay)
        decision = route(case["ticket"], complete)
        if decision.usage:
            tokens += decision.usage.prompt_tokens + decision.usage.completion_tokens
        if decision.model:
            models.add(decision.model)
        if decision.reason not in MODEL_REASONS:
            not_scored[case["id"]] = decision.reason
            continue
        right = decision.queue == case["expected"]
        correct += right
        review += decision.queue == "review"
        if not right and decision.queue != "review":
            wrong_routes.append(case["id"])
        seen = categories.setdefault(case["category"], [0, 0])
        seen[0] += right
        seen[1] += 1
    scored = len(cases) - len(not_scored)
    return {
        "cases": [case["id"] for case in cases],
        "complete": not not_scored,
        "accuracy": correct / scored if scored else 0.0,
        "review_rate": review / scored if scored else 0.0,
        "wrong_routes": wrong_routes,
        "not_scored": not_scored,
        "by_category": {name: f"{ok}/{of}" for name, (ok, of) in categories.items()},
        "tokens": tokens,
        "models": sorted(models),
    }


def compare(baseline: dict, candidate: dict) -> list[str]:
    """Return the reasons a candidate should not replace the baseline."""
    if not (baseline["complete"] and candidate["complete"]):
        return ["A run is incomplete. Repeat it before comparing."]
    if baseline["cases"] != candidate["cases"]:
        return ["The runs used different cases."]
    problems = []
    if candidate["accuracy"] < baseline["accuracy"]:
        problems.append("Lower accuracy than the baseline.")
    if new := sorted(set(candidate["wrong_routes"]) - set(baseline["wrong_routes"])):
        problems.append(f"New wrong route: {', '.join(new)}")
    return problems


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway")
    parser.add_argument("--audience", type=UUID)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--output", type=Path, help="Write the report as JSON")
    parser.add_argument("--baseline", type=Path, help="Fail if worse than this report")
    parser.add_argument(
        "--delay",
        type=float,
        default=6.5,
        help="Seconds between gateway calls, to stay within the request limit",
    )
    args = parser.parse_args(argv)
    if bool(args.gateway) != bool(args.audience):
        parser.error("Provide both --gateway and --audience for Azure")
    if args.gateway and not re.fullmatch(ORIGIN, args.gateway):
        parser.error("Expected a public Azure API Management origin")
    cases = load(args.cases)
    if not args.gateway:
        print("Simulated keyword fixture. It tests this command, not a model.")
        result = score(cases, fixture)
    else:
        credential = AzureCliCredential()

        def token() -> str:
            return credential.get_token(f"api://{args.audience}/.default").token

        with httpx.Client(base_url=args.gateway, timeout=15) as client:
            result = score(cases, partial(classify, client, token), args.delay)
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}, indent=2))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.baseline:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        if problems := compare(baseline, result):
            raise SystemExit("\n".join(problems))
    elif not result["complete"]:
        raise SystemExit("Some cases were not scored.")


if __name__ == "__main__":
    main()
