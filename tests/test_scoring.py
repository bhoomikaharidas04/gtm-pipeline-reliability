
from datetime import date

from gtm.scoring import score_account


CONFIG = {
    'weights': {
        'signal_types': {'hiring': 30, 'news': 5},
        'keywords': {'engineer': 10},
        'recency': {'max_age_days': 30, 'bonus': 10},
        'employee_count': {'min': 20, 'max': 500, 'bonus': 15},
        'countries': {'DE': 5},
    },
    'threshold_hot': 40,
}

TODAY = date(2026, 12, 9)


def make_account(signal_type, text, signal_date, employees, country='DE'):
    return {
        'signals': [
            {
                'type': signal_type,
                'text': text,
                'date': signal_date,
            }
        ],
        'employee_count': employees,
        'country': country,
    }


def test_strong_account_is_hot_and_explained():
    acc = make_account(
        'hiring',
        'Hiring 5 backend engineers',
        '2026-12-03',
        120,
    )

    result = score_account(acc, CONFIG, TODAY)

    assert result['score'] == 70
    assert result['is_hot'] is True
    assert '+30 hiring signal' in result['reasons']


def test_weak_account_is_not_hot():
    acc = make_account(
        'news',
        'Opened a new shop',
        '2025-01-01',
        8,
    )

    result = score_account(acc, CONFIG, TODAY)

    assert result['score'] == 5
    assert result['is_hot'] is False


def test_unknown_signal_type_scores_zero():
    acc = make_account(
        'weather',
        'Sunny',
        '2025-01-01',
        8,
        country='FR',
    )

    result = score_account(acc, CONFIG, TODAY)

    assert result['score'] == 0

def test_stale_signal_earns_no_signal_points():
    acc = make_account(
        'hiring',
        'Hiring a DevOps lead',
        '2025-01-10',
        90,
    )

    result = score_account(acc, CONFIG, TODAY)

    # Only the company-fit rules score: size 15 + country 5.
    assert result['score'] == 20
    assert 'no signals in the last 90 days' in result['reasons']
    assert '+30 hiring signal' not in result['reasons']


def test_max_signal_age_is_configurable():
    config = dict(CONFIG, max_signal_age_days=3000)

    acc = make_account('hiring', 'Hiring', '2025-01-10', 90)

    assert '+30 hiring signal' in score_account(
        acc, config, TODAY
    )['reasons']