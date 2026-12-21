import json

from gtm import db
from gtm.alert import build_message
from gtm.pipeline import run

HEADER = (
    'company_name,website,country,employee_count,'
    'signal_type,signal_text,signal_date'
)

CONFIG = {
    'weights': {
        'signal_types': {'hiring': 50},
        'keywords': {},
        'recency': {'max_age_days': 30, 'bonus': 10},
        'employee_count': {'min': 20, 'max': 500, 'bonus': 15},
        'countries': {},
    },
    'threshold_hot': 40,
    'max_signal_age_days': 90,
}


class Crm:
    def upsert(self, account):
        return 'created'


def write_csv(tmp_path, name, website):
    from datetime import date, timedelta

    day = (date.today() - timedelta(days=2)).isoformat()
    path = tmp_path / name
    path.write_text(
        '\n'.join([HEADER, f'Co,{website},DE,100,hiring,Hiring,{day}']) + '\n',
        encoding='utf-8'
    )
    return str(path)


def test_summary_lists_only_accounts_from_this_run(tmp_path):
    conn = db.connect(':memory:')

    run(write_csv(tmp_path, 'a.csv', 'first.io'), conn, Crm(), CONFIG)
    counts = run(write_csv(tmp_path, 'b.csv', 'second.io'), conn, Crm(), CONFIG)

    # Both are hot in the database, but only one was in the latest run.
    assert len(db.top_accounts(conn)) == 2

    rows = db.hot_accounts_by_keys(conn, counts['account_keys'])
    text = build_message(rows, counts)

    assert [r['domain'] for r in rows] == ['second.io']
    assert 'second.io' in text and 'first.io' not in text
    assert counts['run_id'] in text
    assert '1 accounts processed (1 new, 0 updated)' in text


def test_summary_says_so_when_nothing_is_hot():
    counts = {'run_id': 'abc', 'read': 3, 'inserted': 1, 'updated': 2,
              'synced': 3, 'failed': 0}

    text = build_message([], counts)

    assert 'No hot accounts in this run.' in text
    assert 'Synced 3/3, failed 0' in text


def test_low_confidence_briefs_are_labelled():
    row = {'domain': 'a.io', 'score': 50, 'brief': 'Thin facts.',
           'brief_confidence': 'low', 'reasons': json.dumps([])}
    counts = {'run_id': 'x', 'read': 1, 'synced': 1, 'failed': 0}

    assert '[low confidence]' in build_message([row], counts)


def test_no_accounts_means_no_rows():
    assert db.hot_accounts_by_keys(db.connect(':memory:'), []) == []