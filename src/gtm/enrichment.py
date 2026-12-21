"""Fill in a company's employee count from its domain.

Providers are tried in order. Every answer is saved in the database, so a
domain is only looked up once. An employee count of 0 means unknown.

python -m gtm.enrichment acme.com          # show what each provider returns
python -m gtm.enrichment acme.com --raw    # also print the raw response
"""
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from gtm import db
from gtm.normalize import normalize_domain
from gtm.retry import PermanentError, TransientError, with_retry

log = logging.getLogger('gtm.enrichment')

APOLLO_URL = 'https://api.apollo.io/api/v1/organizations/enrich'
EXA_URL = 'https://api.exa.ai/search'
MISS_RETRY_DAYS = 30


def parse_retry_after(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def call(session, method: str, url: str, **kwargs) -> dict:
    """One HTTP call. Maps failures to TransientError or PermanentError."""
    try:
        resp = session.request(method, url, timeout=15, **kwargs)
    except (requests.ConnectionError, requests.Timeout) as err:
        raise TransientError(str(err))

    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientError(
            f'HTTP {resp.status_code}',
            retry_after=parse_retry_after(resp.headers.get('Retry-After'))
        )

    if resp.status_code >= 400:
        raise PermanentError(f'HTTP {resp.status_code}: {resp.text[:200]}')

    try:
        return resp.json()
    except ValueError:
        raise PermanentError('response was not valid JSON')


def valid_count(value) -> int | None:
    """A believable employee count, or None."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None

    return number if 0 < number < 5_000_000 else None


class ApolloProvider:
    """Apollo organization enrichment: domain in, estimated employees out."""

    name = 'apollo'

    def __init__(self, api_key: str, session=None):
        self.api_key = api_key
        self.session = session or requests.Session()
        self.last = None

    def employee_count(self, domain: str) -> int | None:
        self.last = call(
            self.session,
            'GET',
            APOLLO_URL,
            params={'domain': domain},
            headers={'x-api-key': self.api_key}
        )
        organization = self.last.get('organization') or {}

        return valid_count(organization.get('estimated_num_employees'))


class ExaProvider:
    """Exa company search. Only trusts a result whose site matches the domain."""

    name = 'exa'

    def __init__(self, api_key: str, session=None):
        self.api_key = api_key
        self.session = session or requests.Session()
        self.last = None

    def employee_count(self, domain: str) -> int | None:
        self.last = call(
            self.session,
            'POST',
            EXA_URL,
            json={
                'query': domain,
                'category': 'company',
                'type': 'auto',
                'numResults': 5,
                'contents': {'highlights': True},
            },
            headers={'x-api-key': self.api_key}
        )

        for result in self.last.get('results') or []:
            if normalize_domain(result.get('url', '')) != domain:
                continue  # a different company: never use its numbers

            for entity in result.get('entities') or []:
                if entity.get('type') != 'company':
                    continue

                properties = entity.get('properties') or {}
                workforce = properties.get('workforce') or {}
                count = valid_count(workforce.get('total'))

                if count:
                    return count

        return None


class Enricher:
    def __init__(self, conn, providers, max_lookups=20, sleep=time.sleep):
        self.conn = conn
        self.providers = providers
        self.max_lookups = max_lookups
        self.sleep = sleep
        self.lookups = 0
        self.disabled = set()  # providers that failed permanently this run

    def _is_fresh(self, cached) -> bool:
        if cached['employee_count']:
            return True

        # An earlier "nobody knows" is only trusted for a while.
        age = datetime.now(timezone.utc) - datetime.fromisoformat(
            cached['fetched_at']
        )
        return age < timedelta(days=MISS_RETRY_DAYS)

    def employee_count(self, domain: str) -> int:
        """Employee count for a domain, or 0 if unknown. Never raises."""
        cached = db.get_enrichment(self.conn, domain)
        if cached and self._is_fresh(cached):
            return cached['employee_count'] or 0

        if self.lookups >= self.max_lookups:
            log.warning('enrichment limit of %d lookups reached', self.max_lookups)
            return 0
        self.lookups += 1

        errors = 0
        for provider in self.providers:
            if provider.name in self.disabled:
                continue

            try:
                count = with_retry(
                    lambda: provider.employee_count(domain),
                    max_attempts=3,
                    sleep=self.sleep
                )
            except PermanentError as err:
                # Usually a bad key or a plan without access. Stop asking.
                log.error('%s failed, skipping it this run: %s', provider.name, err)
                self.disabled.add(provider.name)
                errors += 1
                continue
            except Exception as err:
                log.warning('%s failed for %s: %s', provider.name, domain, err)
                errors += 1
                continue

            if count:
                db.save_enrichment(self.conn, domain, count, provider.name)
                return count

        if errors == 0:
            # Every provider answered and none knew. Remember that.
            db.save_enrichment(self.conn, domain, 0, 'none')

        return 0


def build_enricher(conn):
    """An Enricher from the keys in .env, or None if there are no keys."""
    providers = []

    if os.getenv('APOLLO_API_KEY'):
        providers.append(ApolloProvider(os.environ['APOLLO_API_KEY']))
    if os.getenv('EXA_API_KEY'):
        providers.append(ExaProvider(os.environ['EXA_API_KEY']))

    if not providers:
        return None

    limit = int(os.getenv('ENRICHMENT_MAX_LOOKUPS', '20'))
    return Enricher(conn, providers, max_lookups=limit)


if __name__ == '__main__':
    from dotenv import load_dotenv

    load_dotenv()

    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        raise SystemExit('usage: python -m gtm.enrichment acme.com [--raw]')

    domain = normalize_domain(args[0])
    found_any = False

    for make, key in ((ApolloProvider, 'APOLLO_API_KEY'),
                      (ExaProvider, 'EXA_API_KEY')):
        if not os.getenv(key):
            print(f'{make.name}: no {key} in .env, skipped')
            continue

        provider = make(os.environ[key])
        found_any = True

        try:
            print(f'{provider.name}: {provider.employee_count(domain)}')
        except (TransientError, PermanentError) as err:
            print(f'{provider.name}: failed ({err})')

        if '--raw' in sys.argv and provider.last is not None:
            print(json.dumps(provider.last, indent=2)[:3000])

    if not found_any:
        raise SystemExit('Add APOLLO_API_KEY or EXA_API_KEY to .env first.')