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
class Decision:
    queue: Queue
    reason: str
    usage: Completion | None = None


class Unavailable(Exception):
    """No trustworthy result. Leave the ticket with a human."""


def route(ticket: str, complete: Callable[[str], Completion]) -> Decision:
    if not ticket.strip() or len(ticket.encode("utf-8")) > 4096:
        raise ValueError("Expected 1 to 4096 bytes of nonblank ticket text")
    try:
        result = complete(ticket)
    except Unavailable:
        return Decision("review", "gateway unavailable")
    match result.label.strip():
        case "billing":
            return Decision("billing", "accepted", result)
        case "shipping":
            return Decision("shipping", "accepted", result)
        case "review":
            return Decision("review", "ambiguous", result)
        case _:
            return Decision("review", "unexpected label", result)
