
import logging

from gtm import db
from gtm.crm_client import FakeCRM
from gtm.pipeline import run
from gtm.scoring import load_config


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )

    conn = db.connect()

    counts = run(
        'data/sample_accounts.csv',
        conn,
        FakeCRM(failure_rate=0.3),
        load_config()
    )

    print(counts)


if __name__ == '__main__':
    main()
