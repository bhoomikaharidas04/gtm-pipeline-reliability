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

    conn = db.connect()

    briefer = generate_brief if os.getenv('GEMINI_API_KEY') else None

    path = sys.argv[1] if len(sys.argv) > 1 else 'data/sample_accounts.csv'

    try:
        counts = run(
            path,
            conn,
            get_crm(),
            load_config(),
            briefer=briefer,
            enricher=build_enricher(conn)
        )
    except Exception as err:
        alert.send(f'GTM pipeline CRASHED: {type(err).__name__}. Check logs.')
        raise

    alert.send(
        alert.build_message(db.top_accounts(conn), counts)
    )


if __name__ == '__main__':
    main()