from types import SimpleNamespace

import pytest

from gtm import db
from gtm.enrichment import (
    ApolloProvider, Enricher, ExaProvider, valid_count,
)
from gtm.pipeline import run
from gtm.retry import PermanentError, TransientError


def fake_session(status=200, body=None, headers=None):
    """A stand-in for requests.Session that returns one canned response."""
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return SimpleNamespace(
            status_code=status,
            headers=headers or {},
            text='x',
            json=lambda: body,
        )

    return SimpleNamespace(request=request, calls=calls)


class Stub:
    """A provider that returns canned answers and counts its calls."""

    def __init__(self, name, answer=None, error=None):
        self.name = name
        self.answer = answer
        self.error = error
        self.calls = 0

    def employee_count(self, domain):
        self.calls += 1
        if self.error:
            raise self.error
        return self.answer


def no_sleep(seconds):
    pass


def test_apollo_reads_estimated_employees_from_the_organization():
    session = fake_session(body={'organization': {'estimated_num_employees': 1600}})
    assert ApolloProvider('key', session).employee_count('acme.com') == 1600

    method, url, kwargs = session.calls[0]
    assert method == 'GET'
    assert kwargs['params'] == {'domain': 'acme.com'}
    assert kwargs['headers'] == {'x-api-key': 'key'}  # key in a header, not the URL


def test_apollo_unknown_company_gives_none():
    session = fake_session(body={'organization': None})
    assert ApolloProvider('key', session).employee_count('nobody.io') is None


def test_apollo_errors_are_mapped_like_the_hubspot_client():
    with pytest.raises(TransientError) as info:
        ApolloProvider('k', fake_session(429, {}, {'Retry-After': '3'})).employee_count('a.io')
    assert info.value.retry_after == 3.0

    with pytest.raises(TransientError):
        ApolloProvider('k', fake_session(503, {})).employee_count('a.io')

    with pytest.raises(PermanentError):
        ApolloProvider('k', fake_session(401, {})).employee_count('a.io')


def test_exa_only_trusts_the_result_that_matches_the_domain():
    body = {'results': [
        {'url': 'https://other.com/about', 'entities': [
            {'type': 'company', 'properties': {'workforce': {'total': 9000}}}]},
        {'url': 'https://www.acme.com/', 'entities': [
            {'type': 'company', 'properties': {'workforce': {'total': 120}}}]},
    ]}
    provider = ExaProvider('key', fake_session(body=body))

    assert provider.employee_count('acme.com') == 120


def test_exa_without_company_data_gives_none():
    body = {'results': [{'url': 'https://acme.com/', 'entities': []}]}
    assert ExaProvider('key', fake_session(body=body)).employee_count('acme.com') is None


def test_valid_count_rejects_nonsense():
    assert valid_count('45') == 45
    assert valid_count(0) is None
    assert valid_count(-3) is None
    assert valid_count('many') is None


def test_falls_back_to_the_next_provider_and_caches_the_answer():
    conn = db.connect(':memory:')
    first, second = Stub('apollo'), Stub('exa', answer=80)
    enricher = Enricher(conn, [first, second], sleep=no_sleep)

    assert enricher.employee_count('acme.com') == 80
    assert enricher.employee_count('acme.com') == 80

    assert (first.calls, second.calls) == (1, 1)  # second time: from the database
    assert db.get_enrichment(conn, 'acme.com')['source'] == 'exa'


def test_a_miss_is_remembered_so_credits_are_not_spent_again():
    conn = db.connect(':memory:')
    provider = Stub('apollo')
    enricher = Enricher(conn, [provider], sleep=no_sleep)

    assert enricher.employee_count('nobody.io') == 0
    assert enricher.employee_count('nobody.io') == 0
    assert provider.calls == 1


def test_a_failed_lookup_is_not_remembered_as_a_miss():
    conn = db.connect(':memory:')
    provider = Stub('apollo', error=TransientError('429'))
    enricher = Enricher(conn, [provider], sleep=no_sleep)

    assert enricher.employee_count('acme.com') == 0
    assert db.get_enrichment(conn, 'acme.com') is None


def test_a_provider_with_a_permanent_error_is_skipped_for_the_rest_of_the_run():
    conn = db.connect(':memory:')
    broken = Stub('apollo', error=PermanentError('HTTP 403'))
    working = Stub('exa', answer=50)
    enricher = Enricher(conn, [broken, working], sleep=no_sleep)

    assert enricher.employee_count('a.io') == 50
    assert enricher.employee_count('b.io') == 50
    assert broken.calls == 1


def test_the_lookup_limit_stops_spending():
    conn = db.connect(':memory:')
    provider = Stub('apollo', answer=10)
    enricher = Enricher(conn, [provider], max_lookups=1, sleep=no_sleep)

    assert enricher.employee_count('a.io') == 10
    assert enricher.employee_count('b.io') == 0
    assert provider.calls == 1


def test_pipeline_enriches_only_unknown_counts_and_survives_failures(tmp_path):
    path = tmp_path / 'accounts.csv'
    path.write_text('\n'.join([
        'company_name,website,country,employee_count,signal_type,signal_text,signal_date',
        'Known,known.io,DE,200,news,x,2026-12-01',
        'Unknown,unknown.io,DE,0,news,x,2026-12-01',
        'Broken,broken.io,DE,0,news,x,2026-12-01',
    ]) + '\n', encoding='utf-8')

    class Crm:
        def upsert(self, account):
            return 'created'

    class PickyEnricher:
        def __init__(self):
            self.asked = []

        def employee_count(self, domain):
            self.asked.append(domain)
            return 75 if domain == 'unknown.io' else 0  # broken.io: unknown

    conn = db.connect(':memory:')
    enricher = PickyEnricher()
    config = {
        'weights': {
            'signal_types': {'news': 5}, 'keywords': {},
            'recency': {'max_age_days': 30, 'bonus': 10},
            'employee_count': {'min': 20, 'max': 500, 'bonus': 15},
            'countries': {},
        },
        'threshold_hot': 40,
    }

    run(str(path), conn, Crm(), config, enricher=enricher)

    rows = {r['domain']: r['employee_count'] for r in
            conn.execute('SELECT domain, employee_count FROM accounts')}
    assert enricher.asked == ['unknown.io', 'broken.io']  # known.io not looked up
    assert rows == {'known.io': 200, 'unknown.io': 75, 'broken.io': 0}