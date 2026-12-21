from types import SimpleNamespace

import pytest

from gtm.hubspot_client import HubSpotCRM
from gtm.retry import PermanentError

ACCOUNT = {
    "company_name": "Acme",
    "domain": "acme.io",
    "employee_count": 120,
    "brief": "Call now.",
}

EXISTING = {"results": [{"id": "42"}]}
NOTHING = {"results": []}


def crm_that_finds(search_result):
    """A HubSpotCRM whose HTTP calls are recorded instead of sent."""
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))

        if path.endswith("/search"):
            return search_result

        return {}

    crm = HubSpotCRM("fake-token")
    crm._request = fake_request

    return crm, calls


def test_new_company_is_created_with_everything():
    crm, calls = crm_that_finds(NOTHING)

    assert crm.upsert(ACCOUNT) == "created"

    method, path, body = calls[-1]
    assert (method, path) == ("POST", "/crm/v3/objects/companies")
    assert body["properties"] == {
        "name": "Acme",
        "domain": "acme.io",
        "numberofemployees": "120",
        "description": "Call now.",
    }


def test_existing_company_only_gets_the_headcount():
    crm, calls = crm_that_finds(EXISTING)

    assert crm.upsert(ACCOUNT) == "updated"

    method, path, body = calls[-1]
    assert (method, path) == ("PATCH", "/crm/v3/objects/companies/42")

    # Name and description belong to the sales team once the company exists.
    assert body["properties"] == {"numberofemployees": "120"}


def test_existing_company_with_nothing_to_update_is_left_alone():
    crm, calls = crm_that_finds(EXISTING)

    result = crm.upsert(dict(ACCOUNT, employee_count=0))

    assert result == "unchanged"
    assert [c[0] for c in calls] == ["POST"]  # only the search happened
    assert calls[0][1].endswith("/search")


def test_new_company_without_brief_or_headcount_sends_only_name_and_domain():
    crm, calls = crm_that_finds(NOTHING)

    crm.upsert(dict(ACCOUNT, employee_count=0, brief=None))

    assert calls[-1][2]["properties"] == {"name": "Acme", "domain": "acme.io"}


def test_a_200_response_that_is_not_json_is_a_permanent_error():
    def not_json():
        raise ValueError("no json here")

    response = SimpleNamespace(
        status_code=200, headers={}, text="<html>", content=b"<html>",
        json=not_json,
    )
    crm = HubSpotCRM("fake-token")
    crm.session = SimpleNamespace(request=lambda *a, **k: response)

    with pytest.raises(PermanentError):
        crm._request("GET", "/x")