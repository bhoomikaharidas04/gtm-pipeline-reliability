from datetime import date

import yaml


def load_config(path: str = 'config/scoring.yaml') -> dict:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)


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

    # Only signals that are not too old can earn points.
    max_age = config.get('max_signal_age_days', 90)

    fresh = [
        s for s in account['signals']
        if 0 <= (today - date.fromisoformat(s['date'])).days <= max_age
    ]

    if not fresh:
        reasons.append(f'no signals in the last {max_age} days')

    # Score each distinct signal type once.
    for signal_type in sorted({s['type'] for s in fresh}):
        pts = w['signal_types'].get(signal_type, 0)

        if pts:
            add(pts, f'{signal_type} signal')

    # Score keywords found in the signal text.
    all_text = ' '.join(s['text'].lower() for s in fresh)

    for keyword, pts in w['keywords'].items():
        if keyword in all_text:
            add(pts, f'keyword: {keyword}')

    # Give points for recent signals.
    if fresh:
        newest = max(date.fromisoformat(s['date']) for s in fresh)

        if (today - newest).days <= w['recency']['max_age_days']:
            add(w['recency']['bonus'], 'recent signal')

    # Give points when employee count is in the target range.
    emp = w['employee_count']

    if emp['min'] <= account['employee_count'] <= emp['max']:
        add(emp['bonus'], 'employee count in target range')

    # Give points for target countries.
    country = account['country']
    country_pts = w['countries'].get(country, 0)

    if country_pts:
        add(country_pts, f'country: {country}')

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