
import json
import os
import requests


def build_message(rows, counts: dict) -> str:
    synced = counts['synced']
    total = counts['read']
    failed = counts['failed']

    lines = [
        f'Top accounts today (synced {synced}/{total}, failed {failed})'
    ]

    for i, row in enumerate(rows, start=1):
        domain = row['domain']
        score = row['score']

        why = row['brief'] or ', '.join(json.loads(row['reasons']))

        lines.append(
            f'{i}. {domain} (score {score}): {why}'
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
