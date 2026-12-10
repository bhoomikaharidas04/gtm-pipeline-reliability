
from types import SimpleNamespace

import pytest

from gtm.hubspot_client import HubSpotCRM
from gtm.retry import PermanentError, TransientError


def make_crm(status, headers=None, content=b"data"):
    response = SimpleNamespace(
        status_code=status,
        headers=headers or {},
        text="x",
        content=content,
        json=lambda: {},
    )

    crm = HubSpotCRM("fake-token")
    crm.session = SimpleNamespace(
        request=lambda *args, **kwargs: response
    )

    return crm


def test_429_is_transient_and_keeps_retry_after():
    crm = make_crm(429, {"Retry-After": "3"})

    with pytest.raises(TransientError) as info:
        crm._request("GET", "/x")

    assert info.value.retry_after == 3.0


def test_500_is_transient():
    with pytest.raises(TransientError):
        make_crm(500)._request("GET", "/x")


def test_400_is_permanent():
    with pytest.raises(PermanentError):
        make_crm(400)._request("GET", "/x")


def test_empty_successful_response_returns_empty_dict():
    result = make_crm(204, content=b"")._request("GET", "/x")

    assert result == {}
