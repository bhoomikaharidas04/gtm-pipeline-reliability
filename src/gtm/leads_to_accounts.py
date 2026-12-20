"""Turn discovery results into pipeline input, using automatic rules.

python -m gtm.leads_to_accounts
"""
import csv
import json
from pathlib import Path

LEADS = Path('outputs/leads.json')
OUT = Path('data/discovered_accounts.csv')

FIELDS = [
    'company_name', 'website', 'country', 'employee_count',
    'signal_type', 'signal_text', 'signal_date',
]
COUNTRY_CODES = {
    'germany': 'DE', 'united kingdom': 'UK', 'uk': 'UK', 'france': 'FR',
    'netherlands': 'NL', 'ireland': 'IE', 'sweden': 'SE',
}
MIN_CONFIDENCE = {'medium', 'high'}


def to_country_code(text: str) -> str:
    """'Germany' -> 'DE'. A region or a list of countries -> '' (no bonus)."""
    return COUNTRY_CODES.get(text.strip().lower(), '')


def skip_reason(lead: dict) -> str:
    """Why a lead is not good enough to enter the pipeline ('' = keep it)."""
    if not lead.get('domain'):
        return 'no_domain'
    if lead.get('potential_fit') == 'not_fit':
        return 'not_a_fit'
    if lead.get('confidence') not in MIN_CONFIDENCE:
        return 'low_confidence'
    if not lead.get('evidence_signal'):
        return 'no_evidence'
    return ''


def convert(leads_path=LEADS, out_path=OUT) -> dict:
    report = json.loads(leads_path.read_text(encoding='utf-8'))
    found_on = report['generated_at'][:10]  # YYYY-MM-DD

    rows = []
    counts = {'read': 0, 'kept': 0, 'skipped': {}, 'dates_estimated': 0}

    for lead in report['leads']:
        counts['read'] += 1
        reason = skip_reason(lead)

        if reason:
            counts['skipped'][reason] = counts['skipped'].get(reason, 0) + 1
            continue

        signal_date = lead.get('evidence_date')
        if not signal_date:
            signal_date = found_on  # still listed on the day we found it
            counts['dates_estimated'] += 1

        rows.append({
            'company_name': lead['company_name'],
            'website': lead['domain'],
            'country': to_country_code(lead.get('country', '')),
            'employee_count': 0,  # 0 = unknown; the pipeline never guesses
            'signal_type': lead['signal_type'],
            'signal_text': lead['evidence_signal'],
            'signal_date': signal_date,
        })
        counts['kept'] += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    return counts


if __name__ == '__main__':
    result = convert()
    skipped = ', '.join(
        f'{k}: {v}' for k, v in result['skipped'].items()
    ) or 'none'
    print(f"Leads read: {result['read']}")
    print(f"Leads kept: {result['kept']}")
    print(f'Leads skipped: {skipped}')
    print(f"Dates estimated from discovery day: {result['dates_estimated']}")
    print(f'Written to {OUT}')