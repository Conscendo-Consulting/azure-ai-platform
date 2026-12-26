from functools import partial

import httpx
import pytest

from gateway.client import classify
from gateway.routing import Completion, Usage, route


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
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": label},
                }
            ],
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

    assert via_gateway(handle).usage == Usage(17, 2)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(429),
        httpx.Response(403),
        httpx.Response(503),
        httpx.Response(200, text="invalid"),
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

    assert via_gateway(timeout).reason == "timeout"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "fields", [{"refusal": "declined"}, {"role": "user"}, {"tool_calls": [{}]}]
)
def test_contradictory_completion_cannot_route(fields):
    data = response().json()
    data["choices"][0]["message"].update(fields)
    assert via_gateway(lambda _: httpx.Response(200, json=data)).queue == "review"


def test_unexpected_output_never_enters_decision():
    decision = via_gateway(lambda _: response("synthetic echo"))
    assert decision.queue == "review"
    assert "synthetic echo" not in repr(decision)


@pytest.mark.parametrize(
    "status,reason",
    [
        (401, "authentication"),
        (403, "authorization"),
        (429, "throttled"),
        (503, "upstream"),
    ],
)
def test_operational_reason_contains_no_response_body(status, reason):
    decision = via_gateway(lambda _: httpx.Response(status, text="private detail"))
    assert decision.reason == reason
    assert "private detail" not in repr(decision)


@pytest.mark.parametrize("status", [201, 202, 206])
def test_only_a_final_http_200_can_route(status):
    decision = via_gateway(lambda _: httpx.Response(status, json=response().json()))
    assert decision.queue == "review"
    assert decision.reason == "invalid response"
    assert decision.usage is None


@pytest.mark.parametrize("field", ["function_call", "tool_calls"])
@pytest.mark.parametrize("value", [False, {}, "", 0])
def test_malformed_invocation_metadata_cannot_route(field, value):
    data = response().json()
    data["choices"][0]["message"][field] = value
    decision = via_gateway(lambda _: httpx.Response(200, json=data))
    assert decision.queue == "review"
    assert decision.usage == Usage(17, 2)


@pytest.mark.parametrize(
    "fields,finish,reason",
    [
        ({"content": "ship"}, "length", "invalid response"),
        ({"content": None, "refusal": "no"}, "stop", "refused"),
        ({"content": None}, "content_filter", "filtered"),
        ({"content": "shipping", "role": "user"}, "stop", "invalid response"),
    ],
)
def test_billed_usage_is_kept_when_a_response_is_rejected(fields, finish, reason):
    data = response(finish=finish).json()
    data["choices"][0]["message"].update(fields)
    decision = via_gateway(lambda _: httpx.Response(200, json=data))
    assert (decision.queue, decision.reason) == ("review", reason)
    assert decision.usage == Usage(17, 2)


@pytest.mark.parametrize(
    "reply,reason",
    [
        (httpx.Response(400, json={"error": {"code": "content_filter"}}), "filtered"),
        (httpx.Response(400, json={"error": {"code": "other"}}), "request rejected"),
        (httpx.Response(400, json={"error": "content_filter"}), "request rejected"),
        (httpx.Response(400, json=["content_filter"]), "request rejected"),
        (httpx.Response(400, text="content_filter"), "request rejected"),
    ],
)
def test_a_filtered_ticket_is_not_reported_as_a_broken_request(reply, reason):
    assert via_gateway(lambda _: reply).reason == reason


@pytest.mark.parametrize(
    "fields", [{}, {"message": None}, {"message": {"refusal": "blocked"}}]
)
def test_filter_finish_reason_takes_priority_over_message(fields):
    data = response().json()
    data["choices"] = [{"finish_reason": "content_filter", **fields}]
    decision = via_gateway(lambda _: httpx.Response(200, json=data))
    assert (decision.queue, decision.reason, decision.usage) == (
        "review",
        "filtered",
        Usage(17, 2),
    )
