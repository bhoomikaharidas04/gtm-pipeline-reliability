import logging
import os
import sys

from dotenv import load_dotenv

from gtm import alert, db
from gtm.brief import generate_brief
from gtm.crm_client import FakeCRM
from gtm.enrichment import build_enricher
from gtm.pipeline import run
from gtm.scoring import load_config


def get_crm():
    token = os.getenv('HUBSPOT_TOKEN')

    if token:
        from gtm.hubspot_client import HubSpotCRM
        return HubSpotCRM(token)

    return FakeCRM(failure_rate=0.2)


def main() -> None:
    load_dotenv()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )

    files = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry_run = '--dry-run' in sys.argv

    if not files:
        raise SystemExit(
            'usage: python -m gtm.cli <accounts.csv> [--dry-run]\n'
            'Use data/sample_accounts.csv for the demo data.'
        )

    # A dry run touches nothing: a throwaway database, a fake CRM and no
    # Slack message. It still calls Gemini if GEMINI_API_KEY is set.
    conn = db.connect(':memory:') if dry_run else db.connect()
    crm = FakeCRM(failure_rate=0) if dry_run else get_crm()

    briefer = generate_brief if os.getenv('GEMINI_API_KEY') else None

    try:
        counts = run(
            files[0],
            conn,
            crm,
            load_config(),
            briefer=briefer,
            enricher=None if dry_run else build_enricher(conn)
        )
    except Exception as err:
        alert.send(f'GTM pipeline CRASHED: {type(err).__name__}. Check logs.')
        raise

    rows = db.hot_accounts_by_keys(conn, counts['account_keys'])
    message = alert.build_message(rows, counts)

    if dry_run:
        print('--- DRY RUN: nothing was saved, synced or sent ---')
        print(message)
    else:
        alert.send(message)


if __name__ == '__main__':
    main()