"""Translate the gateway response to the application contract."""

import re
from collections.abc import Callable
from uuid import UUID

import httpx
from azure.core.exceptions import AzureError

from .routing import Completion, Unavailable, Usage


def _filtered(response: httpx.Response) -> bool:
    """Azure OpenAI rejects a blocked prompt with HTTP 400 and this error code."""
    try:
        return response.json()["error"]["code"] == "content_filter"
    except (ValueError, KeyError, TypeError):
        return False


def _request_id(response: httpx.Response) -> str | None:
    try:
        return str(UUID(response.headers["x-request-id"]))
    except (KeyError, ValueError):
        return None


def _model(data: dict) -> str | None:
    name = data.get("model")
    if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
        return name
    return None


def _usage(data: object) -> Usage | None:
    try:
        usage = data["usage"]
        counts = (usage["prompt_tokens"], usage["completion_tokens"])
    except (KeyError, TypeError):
        return None
    if any(type(value) is not int or value < 0 for value in counts):
        return None
    return Usage(*counts)


def classify(client: httpx.Client, token: Callable[[], str], ticket: str) -> Completion:
    request_id = None
    try:
        response = client.post(
            "/support/route",
            headers={
                "Authorization": f"Bearer {token()}",
                "Content-Type": "text/plain; charset=utf-8",
            },
            content=ticket.encode("utf-8"),
        )
        request_id = _request_id(response)
        response.raise_for_status()
        if response.status_code != 200:
            raise Unavailable("invalid response", request_id=request_id)
    except AzureError:
        raise Unavailable("authentication", request_id=request_id) from None
    except httpx.TimeoutException:
        raise Unavailable("timeout", request_id=request_id) from None
    except httpx.HTTPStatusError as error:
        match error.response.status_code:
            case 401:
                raise Unavailable("authentication", request_id=request_id) from None
            case 403:
                raise Unavailable("authorization", request_id=request_id) from None
            case 429:
                raise Unavailable("throttled", request_id=request_id) from None
            case 400 if _filtered(error.response):
                raise Unavailable("filtered", request_id=request_id) from None
            case status if status >= 500:
                raise Unavailable("upstream", request_id=request_id) from None
            case _:
                raise Unavailable("request rejected", request_id=request_id) from None
    except httpx.HTTPError:
        raise Unavailable("transport", request_id=request_id) from None

    # The gateway already judged the model output. Accept only its closed contract.
    try:
        data = response.json()
        queue, reason = data["queue"], data["reason"]
        usage, model = _usage(data), _model(data)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unavailable("invalid response", request_id=request_id) from None
    seen = {"usage": usage, "request_id": request_id, "model": model}
    match queue, reason:
        case ("billing" | "shipping", "accepted") | ("review", "ambiguous"):
            if usage:
                return Completion(
                    queue,
                    usage.prompt_tokens,
                    usage.completion_tokens,
                    request_id,
                    model,
                )
        case (
            "review",
            "unexpected label" | "refused" | "filtered" | "invalid response",
        ):
            raise Unavailable(reason, **seen)
    raise Unavailable("invalid response", **seen)
