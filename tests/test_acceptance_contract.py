"""Offline checks for the sandbox test harness."""

import httpx
import pytest

from acceptance import test_gateway as sandbox


@pytest.mark.parametrize(
    "mode,roles,scope,expected",
    [
        ("missing-role", [], "Other Tickets.Route", True),
        ("missing-scope", ["Ticket.Router"], "Other", True),
        ("missing-role", [], "Other", False),
        ("missing-scope", [], "Other", False),
        ("missing-scope", ["Ticket.Router"], "Other Tickets.Route", False),
        ("missing-role", ["Ticket.Router"], "Tickets.Route", False),
    ],
)
def test_denied_fixture_is_missing_only_the_expected_grant(
    mode, roles, scope, expected
):
    assert sandbox._matches_denial({"roles": roles, "scp": scope}, mode) is expected


@pytest.mark.parametrize(
    "status,message,expected",
    [
        (403, "Missing grant", True),
        (401, "Missing grant", False),
        (403, "Forbidden", False),
        (400, "Missing ticket", False),
    ],
)
def test_only_gateway_grant_rejection_passes(status, message, expected):
    response = httpx.Response(status, json={"message": message})
    assert sandbox._grant_rejected(response) is expected
