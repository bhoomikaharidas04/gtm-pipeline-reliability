from types import SimpleNamespace

from gtm import db
from gtm.hubspot_client import HubSpotCRM

ACCOUNT = {
    'account_key': 'k', 'domain': 'a.io', 'company_name': 'A',
    'country': 'DE', 'employee_count': 0, 'score': 50,
    'reasons': [], 'is_hot': True,
}


def test_cold_account_loses_old_brief():
    conn = db.connect(':memory:')
    db.upsert_account(conn, ACCOUNT)
    db.set_brief(conn, 'k', 'Call now', 'high')
    db.upsert_account(conn, dict(ACCOUNT, score=10, is_hot=False))
    assert db.get_account(conn, 'k')['brief'] is None


def test_same_signal_is_stored_once():
    conn = db.connect(':memory:')
    signal = {'type': 'news', 'text': 'x', 'date': '2026-12-01'}
    db.add_signals(conn, 'k', [signal])
    db.add_signals(conn, 'k', [signal])
    assert db.get_signals(conn, 'k') == [signal]


def test_unknown_employee_count_is_not_sent():
    sent = []
    crm = HubSpotCRM('fake-token')

    def fake_request(method, path, **kwargs):
        sent.append(kwargs['json'])
        return {}

    crm._request = fake_request
    crm.upsert(ACCOUNT)
    assert 'numberofemployees' not in sent[-1]['properties']