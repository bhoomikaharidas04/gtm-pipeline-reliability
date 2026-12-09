
import hashlib
from urllib.parse import urlparse


def normalize_domain(value: str) -> str:
    """https://www.Acme.com/about -> acme.com"""
    value = (value or '').strip().lower()

    if not value:
        return ''

    if '//' not in value:
        value = '//' + value

    host = urlparse(value).netloc
    host = host.split('@')[-1].split(':')[0]

    if host.startswith('www.'):
        host = host[4:]

    return host


def make_account_key(domain: str) -> str:
    """Same domain always gives the same key."""
    return 'ACC_' + hashlib.sha256(domain.encode('utf-8')).hexdigest()[:16]
