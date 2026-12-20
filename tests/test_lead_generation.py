from gtm.lead_generation import _validate_candidates, validate_and_dedupe_leads

RESULTS = [
    {'url': 'https://acme.io/', 'title': 'Acme', 'snippet': 'x'},
    {'url': 'https://www.linkedin.com/jobs/view/ciso-at-acme-1', 'title': 'CISO', 'snippet': 'x'},
]
LEAD = {
    'company_name': 'Acme',
    'company_website': 'https://acme.io',
    'signal_type': 'hiring',
    'evidence_signal': 'Hiring a CISO',
    'evidence_summary': 'Acme is hiring a CISO.',
    'source_urls': ['https://acme.io/', 'https://www.linkedin.com/jobs/view/ciso-at-acme-1'],
}


def test_confirmed_lead_is_accepted():
    leads = validate_and_dedupe_leads([LEAD], RESULTS)
    assert [l['domain'] for l in leads] == ['acme.io']


def test_made_up_source_url_is_rejected():
    fake = dict(LEAD, source_urls=['https://made-up.example/story'])
    accepted, unresolved, rejected = _validate_candidates([fake], RESULTS)
    assert accepted == [] and len(rejected) == 1


def test_job_board_is_not_a_company_domain():
    board = dict(LEAD, company_website='https://www.linkedin.com/company/acme',
                 source_urls=['https://www.linkedin.com/jobs/view/ciso-at-acme-1'])
    accepted, unresolved, _ = _validate_candidates([board], RESULTS)
    assert accepted == [] and len(unresolved) == 1


def test_same_company_twice_is_merged():
    assert len(validate_and_dedupe_leads([LEAD, dict(LEAD)], RESULTS)) == 1


def test_unknown_signal_type_is_rejected():
    odd = dict(LEAD, signal_type='weather')
    _, _, rejected = _validate_candidates([odd], RESULTS)
    assert len(rejected) == 1