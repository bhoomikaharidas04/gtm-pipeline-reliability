
import json
from gtm.alert import build_message

COUNTS = {
    'read': 6,
    'synced': 5,
    'failed': 1
}


def test_message_shows_health_and_accounts():
    rows = [
        {
            'domain': 'acme.com',
            'score': 85,
            'brief': 'Call now.',
            'reasons': '[]'
        }
    ]

    text = build_message(rows, COUNTS)

    assert 'failed 1' in text
    assert 'acme.com' in text
    assert 'Call now.' in text


def test_message_falls_back_to_score_reasons_without_brief():
    reasons = json.dumps(['+30 hiring signal'])

    rows = [
        {
            'domain': 'acme.com',
            'score': 30,
            'brief': None,
            'reasons': reasons
        }
    ]

    text = build_message(rows, COUNTS)

    assert '+30 hiring signal' in text
