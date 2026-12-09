
from pathlib import Path

from gtm import db
from gtm.crm_client import FakeCRM
from gtm.pipeline import run
from gtm.scoring import load_config


ROOT = Path(__file__).resolve().parent.parent

CSV = str(ROOT / 'data' / 'sample_accounts.csv')

CONFIG = load_config(str(ROOT / 'config' / 'scoring.yaml'))


def no_sleep(seconds):
    pass


def test_rerun_creates_no_duplicates():
    conn = db.connect(':memory:')
    crm = FakeCRM(failure_rate=0.0)

    first = run(CSV, conn, crm, CONFIG, sleep=no_sleep)
    second = run(CSV, conn, crm, CONFIG, sleep=no_sleep)

    assert first['inserted'] == 6
    assert second['inserted'] == 0
    assert second['updated'] == 6

    assert db.count_accounts(conn) == 6
    assert len(crm.records) == 6


def test_failures_recover_on_rerun():
    conn = db.connect(':memory:')
    crm = FakeCRM(failure_rate=0.5, seed=42)

    for _ in range(5):
        counts = run(CSV, conn, crm, CONFIG, sleep=no_sleep)

        if counts['failed'] == 0:
            break

    assert counts['failed'] == 0
    assert len(crm.records) == db.count_accounts(conn) == 6
