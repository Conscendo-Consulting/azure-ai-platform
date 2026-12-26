from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

Queue = Literal["billing", "shipping", "review"]


@dataclass(frozen=True)
class Completion:
    label: str
    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True)
class Decision:
    queue: Queue
    reason: str
    usage: Usage | None = None


class Unavailable(Exception):
    """A bounded failure category safe for operational reporting."""

    def __init__(
        self,
        reason: Literal[
            "authentication",
            "authorization",
            "throttled",
            "upstream",
            "timeout",
            "transport",
            "invalid response",
            "refused",
            "filtered",
            "request rejected",
        ],
        usage: Usage | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        # Set when a completed call was billed but its answer cannot be used.
        self.usage = usage


def route(ticket: str, complete: Callable[[str], Completion]) -> Decision:
    if not ticket.strip() or len(ticket.encode("utf-8")) > 4096:
        raise ValueError("Expected 1 to 4096 bytes of nonblank ticket text")
    try:
        result = complete(ticket)
    except Unavailable as failure:
        return Decision("review", failure.reason, failure.usage)
    usage = Usage(result.prompt_tokens, result.completion_tokens)
    match result.label.strip():
        case "billing":
            return Decision("billing", "accepted", usage)
        case "shipping":
            return Decision("shipping", "accepted", usage)
        case "review":
            return Decision("review", "ambiguous", usage)
        case _:
            return Decision("review", "unexpected label", usage)
