"""Receives inbound leads: POST /webhooks/inbound-lead"""
import hmac
import logging
import os
from datetime import date

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from gtm import db
from gtm.cli import get_crm
from gtm.leads_to_accounts import to_country_code
from gtm.normalize import make_account_key, normalize_domain
from gtm.retry import PermanentError, TransientError, with_retry
from gtm.scoring import load_config, score_account

load_dotenv()
log = logging.getLogger('gtm.webhook')
app = FastAPI()


FREE_EMAIL = {
    'gmail.com', 'googlemail.com', 'outlook.com', 'hotmail.com', 'live.com',
    'yahoo.com', 'icloud.com', 'proton.me', 'protonmail.com', 'gmx.de',
    'gmx.net', 'web.de', 'aol.com',
}


class InboundLead(BaseModel):
    company_name: str = Field(min_length=1, max_length=200)
    email: str = Field(default='', max_length=200)
    website: str = Field(default='', max_length=300)
    country: str = Field(default='', max_length=60)
    headcount: str = Field(default='', max_length=30)  # a range, e.g. '26-50'
    employee_count: int = Field(default=0, ge=0)
    message: str = Field(default='', max_length=1000)


def headcount_to_number(text: str) -> int:
    """'26-50' -> 38, '751-2.000' -> 1375, '2.001+' -> 2001, '' -> 0."""
    parts = []
    for chunk in text.replace('+', '').split('-'):
        digits = ''.join(ch for ch in chunk if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return sum(parts) // len(parts) if parts else 0


def find_domain(lead: InboundLead) -> str:
    """Use the website if given, else the work email. Free mail gives none."""
    domain = normalize_domain(lead.website)

    if not domain and '@' in lead.email:
        domain = lead.email.rsplit('@', 1)[1].strip().lower()

    if domain in FREE_EMAIL or '.' not in domain:
        return ''

    return domain


def country_code(text: str) -> str:
    text = text.strip()
    return text.upper() if len(text) == 2 else to_country_code(text)


def sync_to_crm(account: dict) -> None:
    conn = db.connect()
    try:
        crm = get_crm()
        with_retry(lambda: crm.upsert(account))
        db.mark_synced(conn, account['account_key'])
    except (TransientError, PermanentError) as err:
        db.log_error(conn, 'webhook', account['account_key'], str(err))
        log.error('sync failed for %s: %s', account['domain'], err)
    finally:
        conn.close()


@app.get('/health')
def health() -> dict:
    return {'status': 'ok'}


@app.post('/webhooks/inbound-lead', status_code=202)
def inbound_lead(
    lead: InboundLead,
    tasks: BackgroundTasks,
    x_webhook_secret: str = Header(default=''),
) -> dict:
    secret = os.getenv('WEBHOOK_SECRET', '')

    # no secret configured = reject everything
    if not secret or not hmac.compare_digest(
        x_webhook_secret.encode(), secret.encode()
    ):
        raise HTTPException(401, 'bad secret')

    domain = find_domain(lead)
    if not domain:
        raise HTTPException(422, 'need a website or a work email address')

    key = make_account_key(domain)
    conn = db.connect()
    try:
        db.add_signals(conn, key, [{
            'type': 'inbound_lead',
            'text': lead.message or 'Inbound form submission',
            'date': date.today().isoformat(),
        }])

        old = db.get_account(conn, key)
        account = {
            'account_key': key,
            'domain': domain,
            # a web form must not blank out what we already know
            'company_name': old['company_name'] if old else lead.company_name,
            'country': country_code(lead.country)
            or (old['country'] if old else ''),
            'employee_count': lead.employee_count
            or headcount_to_number(lead.headcount)
            or (old['employee_count'] if old else 0),
            'signals': db.get_signals(conn, key),
        }
        account.update(score_account(account, load_config()))
        db.upsert_account(conn, account)
    finally:
        conn.close()

    tasks.add_task(sync_to_crm, account)
    return {'account_key': key, 'score': account['score']}