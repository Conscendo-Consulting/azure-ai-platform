"""Translate the gateway response to the application contract."""

from collections.abc import Callable

import httpx
from azure.core.exceptions import AzureError

from .routing import Completion, Unavailable, Usage


def _filtered(response: httpx.Response) -> bool:
    """Azure OpenAI rejects a blocked prompt with HTTP 400 and this error code."""
    try:
        return response.json()["error"]["code"] == "content_filter"
    except (ValueError, KeyError, TypeError):
        return False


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
    try:
        response = client.post(
            "/support/route",
            headers={
                "Authorization": f"Bearer {token()}",
                "Content-Type": "text/plain; charset=utf-8",
            },
            content=ticket.encode("utf-8"),
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise Unavailable("invalid response")
    except AzureError:
        raise Unavailable("authentication") from None
    except httpx.TimeoutException:
        raise Unavailable("timeout") from None
    except httpx.HTTPStatusError as error:
        match error.response.status_code:
            case 401:
                raise Unavailable("authentication") from None
            case 403:
                raise Unavailable("authorization") from None
            case 429:
                raise Unavailable("throttled") from None
            case 400 if _filtered(error.response):
                raise Unavailable("filtered") from None
            case status if status >= 500:
                raise Unavailable("upstream") from None
            case _:
                raise Unavailable("request rejected") from None
    except httpx.HTTPError:
        raise Unavailable("transport") from None

    usage = None
    try:
        data = response.json()
        usage = _usage(data)
        (choice,) = data["choices"]
        if choice.get("finish_reason") == "content_filter":
            raise Unavailable("filtered", usage)
        message = choice["message"]
        if message.get("refusal") is not None:
            raise Unavailable("refused", usage)
        label = message["content"]
        if (
            usage is None
            or choice["finish_reason"] != "stop"
            or message.get("role") != "assistant"
            or message.get("tool_calls") not in (None, [])
            or message.get("function_call") is not None
            or not isinstance(label, str)
        ):
            raise Unavailable("invalid response", usage)
        return Completion(label, usage.prompt_tokens, usage.completion_tokens)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        # Avoid copying upstream responses or prompts into exceptions and logs.
        raise Unavailable("invalid response", usage) from None
