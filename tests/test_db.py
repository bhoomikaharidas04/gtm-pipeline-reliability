from gtm import db
ACCOUNT = {
    'account_key': 'ACC_1',
    'domain': 'acme.com',
    'company_name': 'Acme',
    'country': 'DE',
    'employee_count': 10,
    'score': 50,
    'reasons': ['+30 hiring signal'],
    'is_hot': True,
}
def test_upsert_twice_creates_one_row():
    conn = db.connect(':memory:')
    assert db.upsert_account(conn, ACCOUNT) == 'inserted'
    assert db.upsert_account(conn, ACCOUNT) == 'updated'
    assert db.count_accounts(conn) == 1
def test_upsert_updates_changed_values():
    conn = db.connect(':memory:')
    db.upsert_account(conn, ACCOUNT)
    db.upsert_account(conn, dict(ACCOUNT, score=80))
    row = conn.execute('SELECT score FROM accounts').fetchone()
    assert row['score'] == 80
def test_run_audit_row_is_written():
    conn = db.connect(':memory:')
    run_id = db.start_run(conn)
    counts = {'read': 6, 'inserted': 6, 'updated': 0, 'synced': 5, 'failed': 
1}
    db.finish_run(conn, run_id, 'partial', counts)
    row = conn.execute('SELECT status, failed FROM runs WHERE run_id = ?', 
(run_id,)).fetchone()
    assert row['status'] == 'partial'
    assert row['failed'] == 1