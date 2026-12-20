from fastapi.testclient import TestClient

from gtm import db
from gtm.webhook import (
    FREE_EMAIL, InboundLead, app, find_domain, headcount_to_number,
)

URL = '/webhooks/inbound-lead'
LEAD = {
    'company_name': 'Acme', 'email': 'jo@acme.io',
    'country': 'Germany', 'headcount': '26-50',
}


def test_headcount_ranges_and_work_email_domains():
    assert headcount_to_number('26-50') == 38
    assert headcount_to_number('751-2.000') == 1375
    assert headcount_to_number('2.001+') == 2001
    assert headcount_to_number('') == 0

    work = InboundLead(company_name='A', email='jo@acme.io')
    free = InboundLead(company_name='A', email='jo@gmail.com')
    assert find_domain(work) == 'acme.io'
    assert find_domain(free) == ''
    assert 'gmail.com' in FREE_EMAIL


def test_webhook(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_URL', str(tmp_path / 't.db'))
    monkeypatch.setenv('WEBHOOK_SECRET', 'test-secret')
    monkeypatch.setenv('HUBSPOT_TOKEN', '')  # never touch a real CRM
    client = TestClient(app)

    assert client.post(URL, json=LEAD).status_code == 401

    good = {'X-Webhook-Secret': 'test-secret'}
    first = client.post(URL, json=LEAD, headers=good)
    assert first.status_code == 202
    assert client.post(URL, json=LEAD, headers=good).status_code == 202

    gmail = dict(LEAD, email='jo@gmail.com')
    assert client.post(URL, json=gmail, headers=good).status_code == 422

    conn = db.connect()
    assert db.count_accounts(conn) == 1
    acct = db.get_account(conn, first.json()['account_key'])
    assert acct['country'] == 'DE' and acct['employee_count'] == 38