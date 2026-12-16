"""Opt-in checks against a dedicated Azure sandbox using the current CLI identity."""

import os
import re
from uuid import UUID

import httpx
import pytest
from azure.identity import AzureCliCredential

pytestmark = pytest.mark.skipif(
    not os.getenv("ROUTER_ORIGIN"), reason="Requires an Azure sandbox"
)


@pytest.fixture(scope="module")
def gateway():
    if os.getenv("ROUTER_ACCESS") not in {"allowed", "denied"}:
        pytest.fail("Set ROUTER_ACCESS to allowed or denied")
    origin = os.environ["ROUTER_ORIGIN"]
    if not re.fullmatch(r"https://[a-z0-9-]+\.azure-api\.net", origin):
        pytest.fail("Expected a sandbox gateway origin")
    with httpx.Client(base_url=origin, timeout=20) as client:
        yield client


@pytest.fixture(scope="module")
def signed(gateway):
    audience = UUID(os.environ["ROUTER_AUDIENCE"])
    token = AzureCliCredential().get_token(f"api://{audience}/.default").token

    def send(body=b" ", media="text/plain"):
        return gateway.post(
            "/support/route",
            headers={"Authorization": f"Bearer {token}", "Content-Type": media},
            content=body,
        )

    return send


def test_unsigned_request(gateway):
    assert gateway.post("/support/route", content=b"test").status_code == 401


@pytest.mark.skipif(
    os.getenv("ROUTER_ACCESS") != "denied",
    reason="Use an identity without the required grant",
)
def test_missing_grant(signed):
    assert signed(b"test").status_code == 401


@pytest.mark.skipif(
    os.getenv("ROUTER_ACCESS") != "allowed", reason="Use an authorized identity"
)
def test_input_controls_and_rate_limit(signed):
    assert signed(b"test", "application/json").status_code == 415
    assert signed(b"").status_code == 400
    assert signed(b"\xff").status_code == 400
    assert signed(b"x" * 4097).status_code in {400, 413}
    reply = signed(b"My parcel arrived late.")
    assert reply.status_code == 200
    (choice,) = reply.json()["choices"]
    if (
        choice["finish_reason"] != "stop"
        or choice["message"].get("refusal") is not None
        or choice["message"]["content"].strip() != "shipping"
    ):
        pytest.fail("Expected a complete shipping classification")
    # Rejected blank inputs consume quota without another inference.
    for _ in range(9):
        status = signed().status_code
        if status == 429:
            return
        assert status == 400
    pytest.fail("No throttle observed within the test budget")
