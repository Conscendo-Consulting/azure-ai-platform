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


REQUEST_ID = "3f2b8c1e-9a4d-4b6f-8e2a-1c5d7f9b0a13"


def response(queue="billing", reason="accepted", tokens=17, **fields):
    body = {
        "queue": queue,
        "reason": reason,
        "usage": {"prompt_tokens": tokens, "completion_tokens": 2},
        "model": "gpt-example-2024-01-01",
        **fields,
    }
    return httpx.Response(200, json=body, headers={"x-request-id": REQUEST_ID})


def test_sends_only_ticket_and_caller_token():
    def handle(request):
        assert request.url.path == "/support/route"
        assert request.content == b"synthetic"
        assert request.headers["authorization"] == "Bearer fixture"
        assert "api-key" not in request.headers
        return response()

    decision = via_gateway(handle)
    assert (decision.queue, decision.usage) == ("billing", Usage(17, 2))
    assert decision.request_id == REQUEST_ID
    assert decision.model == "gpt-example-2024-01-01"


@pytest.mark.parametrize(
    "queue,reason",
    [
        ("shipping", "accepted"),
        ("review", "ambiguous"),
        ("review", "unexpected label"),
        ("review", "refused"),
        ("review", "filtered"),
        ("review", "invalid response"),
    ],
)
def test_gateway_decision_is_preserved_with_its_usage(queue, reason):
    decision = via_gateway(lambda _: response(queue, reason))
    assert (decision.queue, decision.reason, decision.usage) == (
        queue,
        reason,
        Usage(17, 2),
    )
    assert decision.request_id == REQUEST_ID


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, text="invalid"),
        httpx.Response(200, json=[]),
        response("refund"),
        response("billing", "ambiguous"),
        response("review", "accepted"),
        response("review", "made up"),
        response(tokens=-1),
        response(tokens=True),
        response(usage=None),
        response(queue=["billing"]),
    ],
)
def test_a_response_outside_the_contract_cannot_route(reply):
    decision = via_gateway(lambda _: reply)
    assert (decision.queue, decision.reason) == ("review", "invalid response")


@pytest.mark.parametrize("value", ["a b", "x" * 101, 7, None])
def test_unexpected_model_name_is_dropped(value):
    assert via_gateway(lambda _: response(model=value)).model is None


def test_unexpected_output_never_enters_decision():
    decision = via_gateway(lambda _: response("synthetic echo"))
    assert decision.queue == "review"
    assert "synthetic echo" not in repr(decision)


def test_timeout_is_not_blindly_retried():
    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout")

    assert via_gateway(timeout).reason == "timeout"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "status,reason",
    [
        (401, "authentication"),
        (403, "authorization"),
        (429, "throttled"),
        (502, "upstream"),
        (503, "upstream"),
    ],
)
def test_operational_reason_has_a_request_id_and_no_response_body(status, reason):
    reply = httpx.Response(
        status, text="private detail", headers={"x-request-id": REQUEST_ID}
    )
    decision = via_gateway(lambda _: reply)
    assert (decision.reason, decision.request_id) == (reason, REQUEST_ID)
    assert "private detail" not in repr(decision)


def test_request_id_must_be_a_guid():
    reply = httpx.Response(429, headers={"x-request-id": "private detail"})
    assert via_gateway(lambda _: reply).request_id is None


@pytest.mark.parametrize("status", [201, 202, 206])
def test_only_a_final_http_200_can_route(status):
    decision = via_gateway(lambda _: httpx.Response(status, json=response().json()))
    assert (decision.queue, decision.reason) == ("review", "invalid response")
    assert decision.usage is None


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
