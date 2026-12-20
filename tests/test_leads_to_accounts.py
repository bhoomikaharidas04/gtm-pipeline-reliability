import csv
import json

from gtm.leads_to_accounts import convert, skip_reason, to_country_code

LEAD = {
    'company_name': 'Acme', 'domain': 'acme.io', 'country': 'Germany',
    'signal_type': 'hiring', 'evidence_signal': 'Hiring a CISO',
    'evidence_date': None, 'confidence': 'medium', 'potential_fit': 'uncertain',
}


def test_country_names_become_codes_and_regions_stay_blank():
    assert to_country_code('Germany') == 'DE'
    assert to_country_code('Europe') == ''
    assert to_country_code('United Kingdom, France') == ''


def test_weak_leads_are_skipped_with_a_reason():
    assert skip_reason(LEAD) == ''
    assert skip_reason(dict(LEAD, domain='')) == 'no_domain'
    assert skip_reason(dict(LEAD, confidence='low')) == 'low_confidence'
    assert skip_reason(dict(LEAD, potential_fit='not_fit')) == 'not_a_fit'


def test_convert_fills_missing_date_and_writes_pipeline_csv(tmp_path):
    leads = tmp_path / 'leads.json'
    leads.write_text(json.dumps({
        'generated_at': '2026-12-16T16:36:34+00:00',
        'leads': [LEAD, dict(LEAD, domain='b.io', confidence='low')],
    }))
    out = tmp_path / 'accounts.csv'

    counts = convert(leads, out)
    rows = list(csv.DictReader(out.open()))

    assert counts['kept'] == 1 and counts['skipped'] == {'low_confidence': 1}
    assert counts['dates_estimated'] == 1
    assert rows[0]['signal_date'] == '2026-12-16'
    assert rows[0]['country'] == 'DE'