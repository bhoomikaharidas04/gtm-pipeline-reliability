from datetime import date

import yaml


def load_config(path: str = 'config/scoring.yaml') -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)


def fresh_signals(
    signals: list[dict],
    max_age_days: int,
    today: date | None = None
) -> list[dict]:
    """Keep signals dated from today back to max_age_days ago, inclusive.

    Signals older than that, and signals dated in the future, are dropped.
    """
    today = today or date.today()

    return [
        s for s in signals
        if 0 <= (today - date.fromisoformat(s['date'])).days <= max_age_days
    ]


def score_account(
    account: dict,
    config: dict,
    today: date | None = None
) -> dict:
    today = today or date.today()

    w = config['weights']
    points = 0
    reasons: list[str] = []

    def add(pts: int, why: str) -> None:
        nonlocal points
        points += pts
        reasons.append(f'+{pts} {why}')

    max_age = config.get('max_signal_age_days', 90)

    fresh = fresh_signals(account['signals'], max_age, today)

    if not fresh:
        reasons.append(f'no signals in the last {max_age} days')

    # Signal types
    for signal_type in sorted({s['type'] for s in fresh}):
        pts = w['signal_types'].get(signal_type, 0)
        if pts:
            add(pts, f'{signal_type} signal')

    # Keywords
    all_text = ' '.join(s['text'].lower() for s in fresh)

    for keyword, pts in w['keywords'].items():
        if keyword in all_text:
            add(pts, f'keyword: {keyword}')

    # Recency
    if fresh:
        newest = max(date.fromisoformat(s['date']) for s in fresh)

        if (today - newest).days <= w['recency']['max_age_days']:
            add(w['recency']['bonus'], 'recent signal')

    # Employee count
    emp = w.get('employee_count', {})
    employee_count = account.get('employee_count')

    if (
        employee_count is not None
        and emp.get('min') is not None
        and emp.get('max') is not None
        and emp['min'] <= employee_count <= emp['max']
    ):
        add(emp['bonus'], 'employee count in target range')

    # Geography: country bonus takes priority over continent bonus
    country = account.get('country', '').upper()
    country_pts = w.get('countries', {}).get(country, 0)

    if country_pts:
        add(country_pts, f'country: {country}')
    else:
        continent = account.get('continent', '')
        continent_pts = w.get('continents', {}).get(continent, 0)

        if continent_pts:
            add(continent_pts, f'continent: {continent}')

    return {
        'score': points,
        'reasons': reasons,
        'is_hot': points >= config['threshold_hot'],
    }


if __name__ == '__main__':
    from gtm.ingest import load_accounts

    accounts, _ = load_accounts('data/sample_accounts.csv')
    config = load_config()

    scored = [(a, score_account(a, config)) for a in accounts]

    for acc, result in sorted(
        scored, key=lambda pair: -pair[1]['score']
    ):
        print(result['score'], acc['domain'], result['reasons'])