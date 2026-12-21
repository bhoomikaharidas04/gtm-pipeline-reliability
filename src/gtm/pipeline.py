
import logging
import time

from gtm import db
from gtm.ingest import load_accounts
from gtm.retry import PermanentError, TransientError, with_retry
from gtm.scoring import fresh_signals, score_account


log = logging.getLogger('gtm.pipeline')


def run(
    csv_path,
    conn,
    crm,
    config,
    briefer=None,
    sleep=time.sleep,
    enricher=None
) -> dict:
    run_id = db.start_run(conn)

    processed = []  # Account keys handled in this run.

    counts = {
        'read': 0,
        'inserted': 0,
        'updated': 0,
        'synced': 0,
        'failed': 0
    }

    log.info('run %s started', run_id)

    try:
        accounts, report = load_accounts(csv_path)

        for line in report.lines():
            log.info(line)

        counts['read'] = len(accounts)

        for acc in accounts:

            # Enrich employee count only when it is currently unknown.
            if enricher and not acc.get('employee_count'):
                try:
                    enriched_count = enricher.employee_count(
                        acc['domain']
                    )

                    if enriched_count and enriched_count > 0:
                        acc['employee_count'] = enriched_count

                except Exception as err:
                    # Enrichment is optional. Never crash the main pipeline.
                    log.warning(
                        'employee enrichment failed for %s: %s',
                        acc['domain'],
                        err
                    )

            # Keep every signal ever seen, then score on all of them.
            db.add_signals(
                conn,
                acc['account_key'],
                acc['signals']
            )

            acc['signals'] = db.get_signals(
                conn,
                acc['account_key']
            )

            # Score after enrichment so the updated employee count is considered.
            acc.update(score_account(acc, config))

            processed.append(acc['account_key'])

            counts[db.upsert_account(conn, acc)] += 1

            if briefer and acc['is_hot']:
                # The brief only sees fresh signals.
                # The full history stays on acc and in the database.
                brief_input = dict(
                    acc,
                    signals=fresh_signals(
                        acc['signals'],
                        config.get('max_signal_age_days', 90)
                    )
                )

                result = briefer(brief_input)
                acc['brief'] = result['brief']

                db.set_brief(
                    conn,
                    acc['account_key'],
                    result['brief'],
                    result['confidence']
                )

            try:
                with_retry(
                    lambda: crm.upsert(acc),
                    sleep=sleep
                )

                db.mark_synced(conn, acc['account_key'])
                counts['synced'] += 1

            except (TransientError, PermanentError) as err:
                counts['failed'] += 1

                db.log_error(
                    conn,
                    run_id,
                    acc['account_key'],
                    str(err)
                )

                log.error(
                    'sync failed for %s: %s',
                    acc['domain'],
                    err
                )

    except Exception:
        db.finish_run(conn, run_id, 'crashed', counts)

        log.exception('run %s crashed', run_id)
        raise

    status = 'success' if counts['failed'] == 0 else 'partial'

    db.finish_run(conn, run_id, status, counts)

    log.info(
        'run %s finished: %s %s',
        run_id,
        status,
        counts
    )

    # Extra details for the Slack summary.
    # Added after the log line so the log stays short.
    counts['run_id'] = run_id
    counts['account_keys'] = processed

    return counts
