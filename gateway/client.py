"""Translate the gateway response to the application contract."""

from collections.abc import Callable

import httpx
from azure.core.exceptions import AzureError

from .routing import Completion, Unavailable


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
            case status if status >= 500:
                raise Unavailable("upstream") from None
            case _:
                raise Unavailable("request rejected") from None
    except httpx.HTTPError:
        raise Unavailable("transport") from None

    try:
        data = response.json()
        (choice,) = data["choices"]
        message = choice["message"]
        if message.get("refusal") is not None:
            raise Unavailable("refused")
        label = message["content"]
        usage = data["usage"]
        counts = (usage["prompt_tokens"], usage["completion_tokens"])
        if (
            choice["finish_reason"] != "stop"
            or message.get("role") != "assistant"
            or message.get("tool_calls") not in (None, [])
            or message.get("function_call") is not None
            or not isinstance(label, str)
            or any(type(value) is not int or value < 0 for value in counts)
        ):
            raise Unavailable("invalid response")
        return Completion(label, *counts)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        # Avoid copying upstream responses or prompts into exceptions and logs.
        raise Unavailable("invalid response") from None
