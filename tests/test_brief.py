
import json
from types import SimpleNamespace

import pytest

from gtm.brief import generate_brief, parse_brief


ACCOUNT = {
    "domain": "acme.com",
    "company_name": "Acme",
    "country": "DE",
    "employee_count": 10,
    "score": 50,
    "reasons": ["+30 hiring signal"],
    "signals": [
        {
            "type": "hiring",
            "text": "Hiring",
            "date": "2026-12-01",
        }
    ],
}

GOOD = json.dumps({
    "brief": "Call now.",
    "confidence": "high",
})



def fake_client(text):
    def generate_content(**kwargs):
        return SimpleNamespace(text=text)

    return SimpleNamespace(
        models=SimpleNamespace(
            generate_content=generate_content
        )
    )



def test_valid_json_is_parsed():
    assert parse_brief(GOOD) == {
        "brief": "Call now.",
        "confidence": "high",
    }


def test_code_fenced_json_is_parsed():
    fence = "`" * 3
    wrapped = fence + "json\n" + GOOD + "\n" + fence

    assert parse_brief(wrapped)["confidence"] == "high"


def test_invalid_confidence_is_rejected():
    bad = json.dumps({
        "brief": "x",
        "confidence": "certain",
    })

    with pytest.raises(ValueError):
        parse_brief(bad)


def test_garbage_output_falls_back_to_low_confidence():
    out = generate_brief(
        ACCOUNT,
        client=fake_client("not json at all"),
    )

    assert out["confidence"] == "low"


def test_good_output_is_returned():
    out = generate_brief(
        ACCOUNT,
        client=fake_client(GOOD),
    )

    assert out["brief"] == "Call now."
