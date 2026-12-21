import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


SCHEMA = '''
CREATE TABLE IF NOT EXISTS accounts (
    account_key TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    company_name TEXT,
    country TEXT,
    employee_count INTEGER,
    score INTEGER,
    reasons TEXT,
    is_hot INTEGER,
    brief TEXT,
    brief_confidence TEXT,
    first_seen_at TEXT,
    updated_at TEXT,
    synced_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT,
    finished_at TEXT,
    status TEXT,
    records_read INTEGER,
    inserted INTEGER,
    updated INTEGER,
    synced INTEGER,
    failed INTEGER
);

CREATE TABLE IF NOT EXISTS sync_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    account_key TEXT,
    error TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS signals (
    account_key TEXT NOT NULL,
    type TEXT NOT NULL,
    text TEXT NOT NULL,
    date TEXT NOT NULL,
    UNIQUE (account_key, type, text, date)
);

CREATE TABLE IF NOT EXISTS enrichments (
    domain TEXT PRIMARY KEY,
    employee_count INTEGER NOT NULL,
    provider TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
'''


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class PostgresConnection:
    """Lets the SQLite-style queries below run on PostgreSQL."""

    def __init__(self, url: str):
        import psycopg
        from psycopg.rows import dict_row

        # Autocommit: one failed query does not block the next one.
        self.raw = psycopg.connect(
            url,
            autocommit=True,
            row_factory=dict_row
        )

    def execute(self, sql: str, params: tuple = ()):
        return self.raw.execute(sql.replace('?', '%s'), params)

    def executescript(self, script: str) -> None:
        self.raw.execute(
            script.replace(
                'INTEGER PRIMARY KEY AUTOINCREMENT',
                'SERIAL PRIMARY KEY'
            )
        )

    def commit(self) -> None:
        pass  # Autocommit already saved it.

    def close(self) -> None:
        self.raw.close()


def connect(path: str | None = None):
    path = path or os.getenv('DATABASE_URL') or 'data/gtm.db'

    if path.startswith(('postgres://', 'postgresql://')):
        conn = PostgresConnection(path)
    else:
        if path != ':memory:':
            Path(path).parent.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row

    conn.executescript(SCHEMA)
    return conn


def add_signals(conn, key: str, signals: list[dict]) -> None:
    for s in signals:
        conn.execute(
            '''
            INSERT INTO signals (account_key, type, text, date)
            VALUES (?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            ''',
            (key, s['type'], s['text'], s['date'])
        )
    conn.commit()


def get_signals(conn, key: str) -> list[dict]:
    rows = conn.execute(
        'SELECT type, text, date FROM signals WHERE account_key = ?',
        (key,)
    ).fetchall()

    return [dict(row) for row in rows]


def get_account(conn, key: str):
    return conn.execute(
        'SELECT * FROM accounts WHERE account_key = ?',
        (key,)
    ).fetchone()


def upsert_account(conn, account: dict) -> str:
    """Insert or update one account. Returns 'inserted' or 'updated'."""

    key = account['account_key']

    exists = conn.execute(
        'SELECT 1 FROM accounts WHERE account_key = ?',
        (key,)
    ).fetchone()

    conn.execute(
        '''
        INSERT INTO accounts (
            account_key, domain, company_name, country, employee_count,
            score, reasons, is_hot, first_seen_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

        ON CONFLICT(account_key) DO UPDATE SET
            company_name = excluded.company_name,
            country = excluded.country,
            employee_count = excluded.employee_count,
            score = excluded.score,
            reasons = excluded.reasons,
            is_hot = excluded.is_hot,
            updated_at = excluded.updated_at,
            brief = CASE WHEN excluded.is_hot = 1
                         THEN accounts.brief END,
            brief_confidence = CASE WHEN excluded.is_hot = 1
                                    THEN accounts.brief_confidence END
        ''',
        (
            key,
            account['domain'],
            account['company_name'],
            account['country'],
            account['employee_count'],
            account['score'],
            json.dumps(account['reasons']),
            int(account['is_hot']),
            now(),
            now(),
        ),
    )

    conn.commit()

    return 'updated' if exists else 'inserted'


def mark_synced(conn, key: str) -> None:
    conn.execute(
        'UPDATE accounts SET synced_at = ? WHERE account_key = ?',
        (now(), key)
    )
    conn.commit()


def set_brief(conn, key: str, brief: str, confidence: str) -> None:
    conn.execute(
        '''
        UPDATE accounts
        SET brief = ?, brief_confidence = ?
        WHERE account_key = ?
        ''',
        (brief, confidence, key)
    )
    conn.commit()


def start_run(conn) -> str:
    run_id = uuid.uuid4().hex[:8]

    conn.execute(
        'INSERT INTO runs (run_id, started_at, status) VALUES (?, ?, ?)',
        (run_id, now(), 'running')
    )

    conn.commit()

    return run_id


def finish_run(conn, run_id: str, status: str, counts: dict) -> None:
    conn.execute(
        '''
        UPDATE runs
        SET finished_at = ?, status = ?, records_read = ?, inserted = ?,
            updated = ?, synced = ?, failed = ?
        WHERE run_id = ?
        ''',
        (
            now(),
            status,
            counts['read'],
            counts['inserted'],
            counts['updated'],
            counts['synced'],
            counts['failed'],
            run_id,
        )
    )

    conn.commit()


def log_error(conn, run_id: str, key: str, error: str) -> None:
    conn.execute(
        '''
        INSERT INTO sync_errors (run_id, account_key, error, created_at)
        VALUES (?, ?, ?, ?)
        ''',
        (run_id, key, error, now())
    )

    conn.commit()


def count_accounts(conn) -> int:
    return conn.execute(
        'SELECT COUNT(*) AS n FROM accounts'
    ).fetchone()['n']


def hot_accounts_by_keys(conn, keys: list[str], limit: int = 5) -> list:
    """The best hot accounts among the given account keys (one run's)."""
    if not keys:
        return []

    marks = ', '.join('?' for _ in keys)

    return conn.execute(
        f'SELECT * FROM accounts WHERE is_hot = 1 '
        f'AND account_key IN ({marks}) '
        f'ORDER BY score DESC LIMIT ?',
        (*keys, limit)
    ).fetchall()


def top_accounts(conn, limit: int = 5) -> list:
    return conn.execute(
        'SELECT * FROM accounts WHERE is_hot = 1 '
        'ORDER BY score DESC LIMIT ?',
        (limit,)
    ).fetchall()


def get_enrichment(conn, domain: str):
    """Retrieve a cached employee-count enrichment."""
    return conn.execute(
        '''
        SELECT
            domain,
            employee_count,
            provider,
            provider AS source,
            fetched_at
        FROM enrichments
        WHERE domain = ?
        ''',
        (domain,)
    ).fetchone()



def save_enrichment(
    conn,
    domain: str,
    employee_count: int,
    provider: str
) -> None:
    """Save or update an employee-count enrichment."""
    conn.execute(
        '''
        INSERT INTO enrichments (
            domain,
            employee_count,
            provider,
            fetched_at
        )
        VALUES (?, ?, ?, ?)
        ON CONFLICT(domain) DO UPDATE SET
            employee_count = excluded.employee_count,
            provider = excluded.provider,
            fetched_at = excluded.fetched_at
        ''',
        (domain, employee_count, provider, now())
    )
    conn.commit()