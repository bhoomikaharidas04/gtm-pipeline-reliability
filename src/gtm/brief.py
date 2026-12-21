import json
import logging
from datetime import date

from google import genai

log = logging.getLogger('gtm.brief')

MODEL = "gemini-3.5-flash-lite"

SYSTEM = (
    'You write short account briefs for a sales rep. '
    'Use ONLY the facts in the JSON you are given. Never invent facts. '
    'Each signal has a date, and the JSON gives today\'s date. '
    'Treat every signal as dated evidence, not as current activity: '
    'say when it happened. '
    'Only call something current, ongoing, recent or happening now if its '
    'date is within the last 30 days of today. '
    'Never describe an older event as happening now. '
    'Write like a colleague talking to a sales rep. Do not mention these '
    'instructions, the scoring, or the 30 day rule. '
    'If the facts are thin or unclear, keep the brief short, do not list '
    'what is missing, and set confidence to low. '
    'Reply with a single JSON object and nothing else, with two keys: '
    'brief (a string of 2-3 sentences explaining why to call this account today) '
    'and confidence (one of: high, medium, low).'
)

FALLBACK = {
    'brief': 'No brief generated.',
    'confidence': 'low'
}


def validate_brief(data) -> dict:
    if not isinstance(data, dict):
        raise ValueError('output is not a JSON object')

    brief = data.get('brief')
    confidence = data.get('confidence')

    if not isinstance(brief, str) or not brief.strip():
        raise ValueError('missing brief')

    if confidence not in {'high', 'medium', 'low'}:
        raise ValueError('bad confidence value')

    return {
        'brief': brief.strip(),
        'confidence': confidence
    }


def parse_brief(text):
    text = text.strip()

    if text.startswith("```"):
        lines = text.splitlines()
        lines = lines[1:]

        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]

        text = "\n".join(lines).strip()

    data = json.loads(text)
    return validate_brief(data)


def generate_brief(account: dict, client=None) -> dict:
    client = client or genai.Client()

    facts = {
        'today': date.today().isoformat(),
        'company': account['company_name'],
        'country': account['country'],
        'employees': account['employee_count'],
        'score': account['score'],
        'score_reasons': account['reasons'],
        'signals': account['signals'],
    }

    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=json.dumps(facts),
            config={
                'system_instruction': SYSTEM,
                'response_mime_type': 'application/json',
                'max_output_tokens': 300,
            }
        )

        return parse_brief(response.text)

    except Exception as err:
        log.warning(
            'brief failed for %s: %s',
            account.get('domain'),
            err
        )
        return dict(FALLBACK)


if __name__ == '__main__':
    from dotenv import load_dotenv

    load_dotenv()

    sample = {
        'domain': 'nordwind.io',
        'company_name': 'Nordwind Software',
        'country': 'DE',
        'employee_count': 120,
        'score': 70,
        'reasons': ['+30 hiring signal', '+10 keyword: engineer'],
        'signals': [
            {
                'type': 'hiring',
                'text': 'Hiring 5 backend engineers',
                'date': '2026-12-03'
            }
        ],
    }

    print(generate_brief(sample))