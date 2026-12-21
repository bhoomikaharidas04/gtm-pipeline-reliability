import json
from datetime import date, timedelta
from types import SimpleNamespace

from gtm import db
from gtm.brief import SYSTEM, generate_brief
from gtm.pipeline import run
from gtm.scoring import fresh_signals, score_account

HEADER = (
    'company_name,website,country,employee_count,'
    'signal_type,signal_text,signal_date'
)

CONFIG = {
    'weights': {
        'signal_types': {'hiring': 30, 'funding': 25, 'news': 5},
        'keywords': {'engineer': 10},
        'recency': {'max_age_days': 30, 'bonus': 10},
        'employee_count': {'min': 20, 'max': 500, 'bonus': 15},
        'countries': {'DE': 5},
    },
    'threshold_hot': 40,
    'max_signal_age_days': 90,
}

FRESH_TEXT = 'Hiring a DevOps engineer'
STALE_TEXT = 'Raised a seed round'
FUTURE_TEXT = 'Opening an office'


class RecordingCRM:
    def __init__(self):
        self.accounts = []

    def upsert(self, account):
        self.accounts.append(account)
        return 'created'


def iso(days_from_today):
    return (date.today() + timedelta(days=days_from_today)).isoformat()


def run_with_mixed_signals(tmp_path):
    """One hot account with a fresh, a stale and a future-dated signal."""
    path = tmp_path / 'accounts.csv'
    path.write_text('\n'.join([
        HEADER,
        f'Acme,acme.com,DE,120,hiring,{FRESH_TEXT},{iso(-5)}',
        f'Acme,acme.com,DE,120,funding,{STALE_TEXT},{iso(-200)}',
        f'Acme,acme.com,DE,120,news,{FUTURE_TEXT},{iso(10)}',
    ]) + '\n', encoding='utf-8')

    conn = db.connect(':memory:')
    crm = RecordingCRM()
    received = []

    def briefer(account):
        received.append(account)
        return {'brief': 'Call now.', 'confidence': 'high'}

    run(str(path), conn, crm, CONFIG, briefer=briefer, sleep=lambda s: None)

    assert len(received) == 1
    return conn, crm, received[0]


def test_stale_signal_is_excluded_from_brief_input(tmp_path):
    _, _, brief_input = run_with_mixed_signals(tmp_path)
    texts = [s['text'] for s in brief_input['signals']]

    assert STALE_TEXT not in texts


def test_fresh_signal_stays_in_brief_input(tmp_path):
    _, _, brief_input = run_with_mixed_signals(tmp_path)
    texts = [s['text'] for s in brief_input['signals']]

    assert texts == [FRESH_TEXT]


def test_future_dated_signal_is_excluded_from_brief_input(tmp_path):
    _, _, brief_input = run_with_mixed_signals(tmp_path)
    texts = [s['text'] for s in brief_input['signals']]

    assert FUTURE_TEXT not in texts


def test_history_stays_in_database_and_on_main_account(tmp_path):
    conn, crm, brief_input = run_with_mixed_signals(tmp_path)

    account = crm.accounts[0]
    key = account['account_key']

    stored = {s['text'] for s in db.get_signals(conn, key)}
    assert stored == {FRESH_TEXT, STALE_TEXT, FUTURE_TEXT}

    # The main account keeps everything. The brief got a separate copy.
    assert len(account['signals']) == 3
    assert brief_input is not account


def test_fresh_signals_window_is_inclusive_and_drops_future():
    today = date(2026, 12, 9)
    signals = [
        {'type': 'a', 'text': 'today', 'date': '2026-12-09'},
        {'type': 'a', 'text': 'oldest allowed', 'date': '2026-09-10'},
        {'type': 'a', 'text': 'one day too old', 'date': '2026-09-09'},
        {'type': 'a', 'text': 'tomorrow', 'date': '2026-12-10'},
    ]

    kept = fresh_signals(signals, 90, today)

    assert [s['text'] for s in kept] == ['today', 'oldest allowed']


def test_scoring_ignores_stale_and_future_signals_as_before():
    today = date(2026, 12, 9)
    fresh = {'type': 'hiring', 'text': 'Hiring 5 backend engineers',
             'date': '2026-12-03'}
    stale = {'type': 'funding', 'text': 'Raised a seed round',
             'date': '2025-01-01'}
    future = {'type': 'news', 'text': 'Opening an office',
              'date': '2027-01-01'}

    def account(signals):
        return {'signals': signals, 'employee_count': 120, 'country': 'DE'}

    only_fresh = score_account(account([fresh]), CONFIG, today)
    mixed = score_account(account([fresh, stale, future]), CONFIG, today)

    assert only_fresh['score'] == 70
    assert mixed == only_fresh


def test_brief_prompt_includes_today_and_dating_rules():
    sent = {}

    def generate_content(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(
            text=json.dumps({'brief': 'Call now.', 'confidence': 'high'})
        )

    client = SimpleNamespace(
        models=SimpleNamespace(generate_content=generate_content)
    )
    account = {
        'company_name': 'Acme', 'country': 'DE', 'employee_count': 10,
        'score': 50, 'reasons': [],
        'signals': [{'type': 'hiring', 'text': 'Hiring', 'date': iso(-5)}],
    }

    result = generate_brief(account, client=client)

    facts = json.loads(sent['contents'])
    assert facts['today'] == date.today().isoformat()
    assert 'older event as happening now' in SYSTEM
    assert set(result) == {'brief', 'confidence'}