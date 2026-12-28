"""Score routing on a labeled synthetic set and compare a candidate to a baseline."""

import argparse
import hashlib
import json
import math
import re
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
from azure.identity import AzureCliCredential

from .__main__ import ORIGIN, fixture
from .client import classify
from .routing import Completion, route

SCHEMA = 1
QUEUES = ("billing", "shipping", "review")
CASES = Path(__file__).parents[1] / "evals" / "tickets.jsonl"
# The model answered, or declined to. Other review reasons say nothing about it.
MODEL_REASONS = {"accepted", "ambiguous", "unexpected label", "refused", "filtered"}


def load(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def dataset_id(cases: list[dict]) -> str:
    """Validate the whole set before spending tokens. Hash all fields in order."""
    if not cases:
        raise ValueError("Empty evaluation set.")
    seen = set()
    for line, item in enumerate(cases, 1):
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) and item[key].strip()
            for key in ("id", "category", "ticket", "expected")
        ):
            raise ValueError(f"Missing or empty field in case {line}.")
        if item["id"] in seen or item["expected"] not in QUEUES:
            raise ValueError(f"Duplicate ID or invalid expected queue in case {line}.")
        if len(item["ticket"].encode("utf-8")) > 4096:
            raise ValueError(f"Ticket in case {line} exceeds 4096 bytes.")
        seen.add(item["id"])
    canonical = json.dumps(
        cases, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def percentile(values: list[float], share: float) -> float:
    """Nearest rank, so the result is always a time that was observed."""
    return sorted(values)[math.ceil(share * len(values)) - 1]


def cost(report: dict, input_price: float, output_price: float) -> dict:
    """Model token spend only, at the prices per million tokens the caller supplies."""
    total = (
        report["prompt_tokens"] * input_price
        + report["completion_tokens"] * output_price
    ) / 1_000_000
    correct = report["correct"]
    return {
        "input_price_per_million": input_price,
        "output_price_per_million": output_price,
        "complete": report["calls_without_usage"] == 0,
        "total": total,
        "per_correct_decision": total / correct if correct else None,
        # A call that returned no usage may still have been billed.
        "calls_without_usage": report["calls_without_usage"],
    }


def effort(report: dict, review_minutes: float, correction_minutes: float) -> dict:
    """The work left for people, from the minutes the caller assumes per ticket."""
    # Every ticket sent to review needs a person, whether or not review was right.
    reviews = [row for row in report["results"].values() if row["actual"] == "review"]
    reviewed = len(reviews)
    model_reviews = sum(row["reason"] in MODEL_REASONS for row in reviews)
    corrected = len(report["wrong_routes"])
    total = reviewed * review_minutes + corrected * correction_minutes
    return {
        "review_minutes_each": review_minutes,
        "correction_minutes_each": correction_minutes,
        "reviewed": reviewed,
        "model_reviews": model_reviews,
        "technical_reviews": reviewed - model_reviews,
        "corrected": corrected,
        "total_minutes": total,
        "minutes_per_ticket": total / len(report["results"]),
    }


def add_review_cost(spend: dict, work: dict, hourly_rate: float, correct: int) -> None:
    """Keep model spend as it was and put the people beside it."""
    spend["hourly_rate"] = hourly_rate
    spend["review_total"] = work["total_minutes"] / 60 * hourly_rate
    spend["total_with_review"] = spend["total"] + spend["review_total"]
    spend["per_correct_decision_with_review"] = (
        spend["total_with_review"] / correct if correct else None
    )


def score(
    cases: list[dict],
    complete: Callable[[str], Completion],
    delay: float = 0,
    *,
    mode: str = "fixture",
) -> dict:
    """Report counts and case IDs. Ticket text stays out of the report."""
    fingerprint = dataset_id(cases)
    started = datetime.now(UTC).isoformat()
    results = {}
    correct, review = 0, 0
    prompt_tokens, completion_tokens, without_usage = 0, 0, 0
    times: list[float] = []
    wrong_routes, not_scored, models, categories = [], {}, set(), {}
    for number, case in enumerate(cases):
        if number:
            time.sleep(delay)
        clock = time.monotonic()
        decision = route(case["ticket"], complete)
        times.append((time.monotonic() - clock) * 1000)
        results[case["id"]] = {
            "expected": case["expected"],
            "actual": decision.queue,
            "reason": decision.reason,
        }
        if decision.usage:
            prompt_tokens += decision.usage.prompt_tokens
            completion_tokens += decision.usage.completion_tokens
        else:
            without_usage += 1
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
        "schema_version": SCHEMA,
        "started_at": started,
        "mode": mode,
        "dataset_sha256": fingerprint,
        "cases": list(results),
        "results": results,
        "complete": not not_scored,
        "accuracy": correct / scored if scored else 0.0,
        "review_rate": review / scored if scored else 0.0,
        "wrong_routes": wrong_routes,
        "not_scored": not_scored,
        "by_category": {name: f"{ok}/{of}" for name, (ok, of) in categories.items()},
        "correct": correct,
        "tokens": prompt_tokens + completion_tokens,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "calls_without_usage": without_usage,
        "latency_ms": {
            "p50": round(percentile(times, 0.5), 1),
            "p95": round(percentile(times, 0.95), 1),
            "max": round(max(times), 1),
        },
        "models": sorted(models),
    }


def _check_writable(path: Path) -> None:
    """Fail before any billed call, without creating or changing the report."""
    if path.exists():
        with path.open("a"):
            pass
    else:
        with tempfile.TemporaryFile(dir=path.parent):
            pass


def _compatible(report: dict, mode: str, fingerprint: str, ids: list[str]) -> list[str]:
    if not isinstance(report, dict) or report.get("schema_version") != SCHEMA:
        return ["Unsupported report schema. Regenerate the baseline."]
    if report.get("complete") is not True or report.get("not_scored") != {}:
        return ["A run is incomplete. Repeat it before comparing."]
    if report.get("problems"):
        return ["That run failed its checks. Use a report that passed."]
    if report.get("mode") != mode or mode not in {"fixture", "gateway"}:
        return ["Cannot compare different evaluation modes."]
    if (
        report.get("dataset_sha256") != fingerprint
        or report.get("cases") != ids
        or not ids
    ):
        return ["The runs used different cases."]
    results = report.get("results")
    accuracy = report.get("accuracy")
    if (
        not isinstance(results, dict)
        or set(results) != set(ids)
        or type(accuracy) not in (int, float)
        or not 0 <= accuracy <= 1
        or not isinstance(report.get("wrong_routes"), list)
    ):
        return ["Invalid report. Regenerate the baseline."]
    wrong = []
    correct = 0
    for key in ids:
        row = results[key]
        if (
            not isinstance(row, dict)
            or row.get("actual") not in QUEUES
            or row.get("expected") not in QUEUES
        ):
            return ["Invalid case result."]
        if row["actual"] == row["expected"]:
            correct += 1
        elif row["actual"] != "review":
            wrong.append(key)
    if wrong != report["wrong_routes"]:
        return ["Inconsistent wrong route list."]
    if correct / len(ids) != accuracy:
        return ["Inconsistent accuracy."]
    return []


def compare(baseline: dict, candidate: dict) -> list[str]:
    """Return the reasons a candidate should not replace the baseline."""
    if (
        not isinstance(candidate, dict)
        or not {"mode", "dataset_sha256", "cases"} <= candidate.keys()
    ):
        return ["Invalid candidate report."]
    for report in (baseline, candidate):
        if errors := _compatible(
            report, candidate["mode"], candidate["dataset_sha256"], candidate["cases"]
        ):
            return errors
    problems = []
    if candidate["accuracy"] < baseline["accuracy"]:
        problems.append("Lower accuracy than the baseline.")
    new = [
        key
        for key in candidate["wrong_routes"]
        if key not in baseline["wrong_routes"]
        or candidate["results"][key]["actual"] != baseline["results"][key]["actual"]
    ]
    if new:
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
    parser.add_argument(
        "--input-price", type=float, help="Price per million input tokens"
    )
    parser.add_argument(
        "--output-price", type=float, help="Price per million output tokens"
    )
    parser.add_argument(
        "--review-minutes", type=float, help="Minutes a person spends per review ticket"
    )
    parser.add_argument(
        "--correction-minutes", type=float, help="Minutes to fix one wrong route"
    )
    parser.add_argument(
        "--hourly-rate",
        type=float,
        help="Cost of a person's hour, in the currency of the token prices",
    )
    parser.add_argument(
        "--min-accuracy", type=float, help="Minimum fraction correct (0 to 1)"
    )
    parser.add_argument(
        "--max-wrong-routes", type=int, help="Maximum incorrect automatic routes"
    )
    parser.add_argument(
        "--deployment", help="Terraform evaluation_metadata JSON for this gateway"
    )
    args = parser.parse_args(argv)
    if args.min_accuracy is not None and not 0 <= args.min_accuracy <= 1:
        parser.error("Expected --min-accuracy between 0 and 1")
    if args.max_wrong_routes is not None and args.max_wrong_routes < 0:
        parser.error("Expected a nonnegative --max-wrong-routes")
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("Expected a finite nonnegative delay")
    prices = (args.input_price, args.output_price)
    if any(p is not None for p in prices) and not all(
        p is not None and math.isfinite(p) and p >= 0 for p in prices
    ):
        parser.error("Provide both --input-price and --output-price, zero or more")
    minutes = (args.review_minutes, args.correction_minutes)
    if any(m is not None for m in minutes) and not all(
        m is not None and math.isfinite(m) and m >= 0 for m in minutes
    ):
        parser.error(
            "Provide both --review-minutes and --correction-minutes, zero or more"
        )
    if args.hourly_rate is not None and not (
        math.isfinite(args.hourly_rate)
        and args.hourly_rate >= 0
        and args.review_minutes is not None
        and args.input_price is not None
    ):
        parser.error(
            "--hourly-rate is zero or more and needs the minutes and both token prices"
        )
    if bool(args.gateway) != bool(args.audience):
        parser.error("Provide both --gateway and --audience for Azure")
    if args.gateway and not re.fullmatch(ORIGIN, args.gateway):
        parser.error("Expected a public Azure API Management origin")
    mode = "gateway" if args.gateway else "fixture"
    baseline = None
    deployment = None
    try:
        for source in (args.baseline, args.cases):
            if (
                args.output
                and source
                and (
                    args.output.resolve() == source.resolve()
                    or (args.output.exists() and args.output.samefile(source))
                )
            ):
                parser.error("Output must be separate from the baseline and cases.")
        if args.output:
            _check_writable(args.output)
        cases = load(args.cases)
        fingerprint = dataset_id(cases)
        if args.baseline:
            baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
            if errors := _compatible(
                baseline, mode, fingerprint, [case["id"] for case in cases]
            ):
                parser.error(errors[0])
        if args.deployment is not None:
            metadata = json.loads(args.deployment)
            keys = ("name", "model", "version", "policy_prompt_sha256")
            if (
                not args.gateway
                or not isinstance(metadata, dict)
                or not all(
                    isinstance(metadata.get(k), str) and metadata[k].strip()
                    for k in keys
                )
                or not re.fullmatch("[a-f0-9]{64}", metadata["policy_prompt_sha256"])
            ):
                parser.error("Expected Terraform evaluation_metadata for a gateway run")
            deployment = {key: metadata[key] for key in keys}
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if not args.gateway:
        print("Simulated keyword fixture. It tests this command, not a model.")
        result = score(cases, fixture)
    else:
        credential = AzureCliCredential()

        def token() -> str:
            return credential.get_token(f"api://{args.audience}/.default").token

        with httpx.Client(base_url=args.gateway, timeout=15) as client:
            result = score(
                cases, partial(classify, client, token), args.delay, mode=mode
            )
    result["deployment"] = deployment
    if args.input_price is not None:
        result["cost"] = cost(result, args.input_price, args.output_price)
    if args.review_minutes is not None:
        result["effort"] = effort(result, args.review_minutes, args.correction_minutes)
        if args.hourly_rate is not None:
            add_review_cost(
                result["cost"], result["effort"], args.hourly_rate, result["correct"]
            )
    result["limits"] = {
        "min_accuracy": args.min_accuracy,
        "max_wrong_routes": args.max_wrong_routes,
    }
    problems = compare(baseline, result) if baseline is not None else []
    if not result["complete"]:
        problems = ["Some cases were not scored."]
    if args.min_accuracy is not None and result["accuracy"] < args.min_accuracy:
        problems.append("Below minimum accuracy.")
    if (
        args.max_wrong_routes is not None
        and len(result["wrong_routes"]) > args.max_wrong_routes
    ):
        problems.append("Too many wrong routes.")
    result["problems"] = problems
    print(
        json.dumps(
            {k: v for k, v in result.items() if k not in {"cases", "results"}}, indent=2
        )
    )
    if args.output:
        report = json.dumps(result, indent=2) + "\n"
        try:
            args.output.write_text(report, encoding="utf-8")
        except OSError as error:
            # The calls are already paid for, so keep the results on screen.
            print(report)
            problems.append(f"Could not write the report: {error}")
    if problems:
        raise SystemExit("\n".join(problems))


if __name__ == "__main__":
    main()
