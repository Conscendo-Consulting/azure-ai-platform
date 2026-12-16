from functools import partial

import httpx
import pytest

from gateway.client import classify
from gateway.routing import Completion, route


@pytest.mark.parametrize("text", ["", "  ", "x" * 4097, "é" * 2049])
def test_input_bound_applies_before_network(text):
    with pytest.raises(ValueError):
        route(text, lambda _: pytest.fail("Unexpected model call"))


@pytest.mark.parametrize(
    "label,expected",
    [
        ("billing", "billing"),
        ("shipping\n", "shipping"),
        ("review", "review"),
        ("shipping or billing", "review"),
        ("", "review"),
        ("refund", "review"),
    ],
)
def test_only_allowed_labels_can_route(label, expected):
    decision = route("test", lambda _: Completion(label, 10, 4))
    assert decision.queue == expected


def via_gateway(handler):
    with httpx.Client(
        base_url="https://demo.example.org", transport=httpx.MockTransport(handler)
    ) as client:
        return route("synthetic", partial(classify, client, lambda: "fixture"))


def response(label="billing", finish="stop", tokens=17):
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": finish, "message": {"content": label}}],
            "usage": {"prompt_tokens": tokens, "completion_tokens": 2},
        },
    )


def test_sends_only_ticket_and_caller_token():
    def handle(request):
        assert request.url.path == "/support/route"
        assert request.content == b"synthetic"
        assert request.headers["authorization"] == "Bearer fixture"
        assert "api-key" not in request.headers
        return response()

    assert via_gateway(handle).usage == Completion("billing", 17, 2)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(429),
        httpx.Response(403),
        httpx.Response(503),
        httpx.Response(200, text="invalid"),
        response(None),
        response(finish="length"),
        response(tokens=-1),
        response(tokens=True),
    ],
)
def test_untrusted_response_goes_to_review(reply):
    decision = via_gateway(lambda _: reply)
    assert decision.queue == "review"
    assert decision.usage is None


def test_timeout_is_not_blindly_retried():
    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout")

    assert via_gateway(timeout).queue == "review"
    assert len(calls) == 1
