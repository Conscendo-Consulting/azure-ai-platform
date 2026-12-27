"""Opt-in checks against a dedicated Azure sandbox using the current CLI identity."""

import base64
import json
import os
import re
from uuid import UUID

import httpx
import pytest
from azure.identity import AzureCliCredential

pytestmark = pytest.mark.skipif(
    not os.getenv("ROUTER_ORIGIN"), reason="Requires an Azure sandbox"
)


REPLY_HEADERS = {
    "cache-control",
    "connection",
    "content-encoding",
    "content-length",
    "content-type",
    "date",
    "request-context",
    "retry-after",
    "strict-transport-security",
    "transfer-encoding",
    "vary",
    "x-content-type-options",
    "x-request-id",
}
ACCESS = os.getenv("ROUTER_ACCESS")
if ACCESS == "denied":  # Original missing-role walkthrough.
    ACCESS = "missing-role"


def _matches_denial(claims: dict, mode: str) -> bool:
    roles = claims.get("roles", [])
    scopes = claims.get("scp", "")
    if not isinstance(roles, list) or not isinstance(scopes, str) or not scopes.split():
        return False
    role = "Ticket.Router" in roles
    scope = "Tickets.Route" in scopes.split()
    return (mode == "missing-role" and scope and not role) or (
        mode == "missing-scope" and role and not scope
    )


def _grant_rejected(reply: httpx.Response) -> bool:
    if reply.status_code != 403:
        return False
    try:
        body = reply.json()
    except ValueError:
        return reply.text.strip() == "Missing grant"
    return isinstance(body, dict) and body.get("message") == "Missing grant"


@pytest.fixture(scope="module")
def gateway():
    if ACCESS not in {"allowed", "missing-role", "missing-scope"}:
        pytest.fail("Set ROUTER_ACCESS to allowed, missing-role or missing-scope")
    origin = os.environ["ROUTER_ORIGIN"]
    if not re.fullmatch(r"https://[a-z0-9-]+\.azure-api\.net", origin):
        pytest.fail("Expected a sandbox gateway origin")
    with httpx.Client(base_url=origin, timeout=20) as client:
        yield client


@pytest.fixture(scope="module")
def signed(gateway):
    audience = UUID(os.environ["ROUTER_AUDIENCE"])
    token = AzureCliCredential().get_token(f"api://{audience}/.default").token

    if ACCESS != "allowed":
        # Only check the fixture shape here. APIM authenticates the actual token.
        try:
            _, payload, _ = token.split(".")
            claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
        except ValueError:
            pytest.fail("Expected a readable sandbox JWT", pytrace=False)
        if not isinstance(claims, dict) or not _matches_denial(claims, ACCESS):
            pytest.fail("Sandbox grants do not match ROUTER_ACCESS", pytrace=False)

    def send(body=b" ", media="text/plain"):
        return gateway.post(
            "/support/route",
            headers={"Authorization": f"Bearer {token}", "Content-Type": media},
            content=body,
        )

    return send


def test_unsigned_request(gateway):
    assert gateway.post("/support/route", content=b"test").status_code == 401


@pytest.mark.parametrize("mode", ["missing-role", "missing-scope"])
def test_missing_grant(mode, signed):
    if ACCESS != mode:
        pytest.skip(f"Requires the {mode} identity")
    # If the grant check is absent, the blank input must fail before inference.
    if not _grant_rejected(signed(b" ")):
        pytest.fail("Expected the gateway's 403 Missing grant response")


@pytest.mark.skipif(ACCESS != "allowed", reason="Use an authorized identity")
def test_input_controls_and_rate_limit(signed):
    assert signed(b"test", "application/json").status_code == 415
    assert signed(b"").status_code == 400
    assert signed(b"\xff").status_code == 400
    assert signed(b"x" * 4097).status_code in {400, 413}
    reply = signed(b"My parcel arrived late.")
    assert reply.status_code == 200
    body = reply.json()
    if set(body) != {"queue", "reason", "usage", "model"}:
        pytest.fail("Expected only the routing decision")
    if (body["queue"], body["reason"]) != ("shipping", "accepted"):
        pytest.fail("Expected a complete shipping classification")
    UUID(reply.headers["x-request-id"])
    if extra := set(reply.headers) - REPLY_HEADERS:
        pytest.fail(f"Unexpected response headers: {sorted(extra)}")
    # Rejected blank inputs consume quota without another inference.
    for _ in range(9):
        status = signed().status_code
        if status == 429:
            return
        assert status == 400
    pytest.fail("No throttle observed within the test budget")
