import json
import os
import requests


def build_message(rows, counts: dict) -> str:
    """The Slack summary for ONE run. rows = that run's hot accounts."""
    synced = counts['synced']
    total = counts['read']
    failed = counts['failed']

    lines = [
        f"Run {counts.get('run_id', '?')}: {total} accounts processed "
        f"({counts.get('inserted', 0)} new, {counts.get('updated', 0)} updated). "
        f'Synced {synced}/{total}, failed {failed}.'
    ]

    if not rows:
        lines.append('No hot accounts in this run.')
        return '\n'.join(lines)

    lines.append('Hot accounts from this run:')

    for i, row in enumerate(rows, start=1):
        domain = row['domain']
        score = row['score']

        why = row['brief'] or ', '.join(json.loads(row['reasons']))

        # Say so when the AI told us the facts were thin.
        low = 'brief_confidence' in row.keys() and \
            row['brief_confidence'] == 'low'
        tag = ' [low confidence]' if low and row['brief'] else ''

        lines.append(
            f'{i}. {domain} (score {score}){tag}: {why}'
        )

    return '\n'.join(lines)


def send(message: str) -> None:
    url = os.getenv('SLACK_WEBHOOK_URL')

    if not url:
        print(message)
        return

    requests.post(
        url,
        json={'text': message},
        timeout=10
    ).raise_for_status()