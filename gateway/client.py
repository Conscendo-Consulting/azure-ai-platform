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
        data = response.json()
        (choice,) = data["choices"]
        label = choice["message"]["content"]
        usage = data["usage"]
        counts = (usage["prompt_tokens"], usage["completion_tokens"])
        if (
            choice["finish_reason"] != "stop"
            or not isinstance(label, str)
            or any(type(value) is not int or value < 0 for value in counts)
        ):
            raise Unavailable
        return Completion(label, *counts)
    except (AzureError, httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        # Avoid copying upstream responses or prompts into exceptions and logs.
        raise Unavailable from None
