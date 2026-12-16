"""Check the gateway template contract. Azure still needs to compile the policy."""

from pathlib import Path
from xml.etree import ElementTree

POLICY = Path(__file__).parents[1] / "infra" / "policy.xml.tftpl"


def test_caller_validation_precedes_backend_authorization():
    inbound = ElementTree.parse(POLICY).find("inbound")
    tags = [item.tag for item in inbound]
    assert (
        tags.index("validate-jwt")
        < tags.index("rate-limit-by-key")
        < tags.index("authentication-managed-identity")
    )
    assert inbound.find("validate-jwt/audiences/audience").text == "${audience}"
    assert {
        node.text
        for node in inbound.findall("validate-jwt/required-claims/claim/value")
    } == {"Ticket.Router", "Tickets.Route"}


def test_caller_cannot_select_a_backend_or_forward_a_key():
    inbound = ElementTree.parse(POLICY).find("inbound")
    assert inbound.find("rewrite-uri").get("copy-unmatched-params") == "false"
    assert inbound.find("set-header[@name='api-key']").get("exists-action") == "delete"
    assert inbound.find("validate-content").get("max-size") == "4096"
    assert '"model", "${deployment}"' in inbound.findtext("set-body")


def test_delegated_claims_and_request_limits_are_enforced_in_template():
    inbound = ElementTree.parse(POLICY).find("inbound")
    jwt = inbound.find("validate-jwt")
    assert (
        jwt.findtext("issuers/issuer")
        == "https://login.microsoftonline.com/${tenant}/v2.0"
    )
    claims = {
        c.get("name"): c.findtext("value") for c in jwt.findall("required-claims/claim")
    }
    assert claims == {"roles": "Ticket.Router", "scp": "Tickets.Route"}
    limit = inbound.find("rate-limit-by-key")
    assert (limit.get("calls"), limit.get("renewal-period")) == ("10", "60")
    assert ".Subject" in limit.get("counter-key")
    assert inbound.find("validate-content").get("size-exceeded-action") == "prevent"
    assert {status.get("code") for status in inbound.findall(".//set-status")} == {
        "400",
        "415",
    }
