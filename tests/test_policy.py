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
        c.get("name"): c.findtext("value")
        for c in inbound.findall("validate-jwt/required-claims/claim")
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


def test_a_valid_token_without_the_grant_is_forbidden_not_unauthenticated():
    inbound = ElementTree.parse(POLICY).find("inbound")
    identity, grant = inbound.findall("validate-jwt")
    assert identity.find("required-claims") is None
    assert identity.get("failed-validation-httpcode") is None
    assert grant.get("failed-validation-httpcode") == "403"
    # The second check must trust the same tokens as the first.
    for path in ("openid-config", "audiences/audience", "issuers/issuer"):
        one, two = identity.find(path), grant.find(path)
        assert (one.text, one.attrib) == (two.text, two.attrib)
    tags = [item.tag for item in inbound]
    last_check = len(tags) - 1 - tags[::-1].index("validate-jwt")
    assert last_check < tags.index("rate-limit-by-key")


def test_classification_is_not_sampled():
    body = ElementTree.parse(POLICY).findtext("inbound/set-body")
    assert 'new JProperty("temperature", 0)' in body


def test_grant_denial_precedes_input_validation_and_has_a_distinct_message():
    inbound = ElementTree.parse(POLICY).find("inbound")
    _, grant = inbound.findall("validate-jwt")
    assert grant.get("failed-validation-error-message") == "Missing grant"
    assert list(inbound).index(grant) < list(inbound).index(inbound.find("choose"))
    assert grant.find("required-claims/claim[@name='scp']").get("separator") == " "


def test_model_spend_is_limited_and_measured_after_the_caller_is_checked():
    inbound = ElementTree.parse(POLICY).find("inbound")
    tags = [item.tag for item in inbound]
    caller, shared = inbound.findall("llm-token-limit")
    assert caller.get("tokens-per-minute") == "${tokens_per_caller_per_minute}"
    assert ".Subject" in caller.get("counter-key")
    assert shared.get("tokens-per-minute") == "${tokens_per_minute}"
    assert shared.get("counter-key") == "support-router"
    assert inbound.find("llm-emit-token-metric") is not None
    assert tags.index("rate-limit-by-key") < tags.index("llm-token-limit")


def test_every_reply_carries_a_request_id():
    root = ElementTree.parse(POLICY).getroot()
    header = "set-header[@name='x-request-id']"
    for section in ("outbound", "on-error"):
        assert root.find(f"{section}/{header}") is not None
    for reply in root.iter("return-response"):
        assert reply.find(header) is not None


def test_backend_headers_are_removed_from_the_reply():
    outbound = ElementTree.parse(POLICY).find("outbound")
    removed = {
        header.get("name")
        for header in outbound.findall("set-header[@exists-action='delete']")
    }
    assert {
        "apim-request-id",
        "azureml-model-session",
        "openai-processing-ms",
        "x-ms-deployment-name",
        "x-ms-region",
        "x-ratelimit-remaining-requests",
        "x-ratelimit-remaining-tokens",
    } <= removed
    assert not removed & {"Retry-After", "x-request-id", "Content-Type"}
