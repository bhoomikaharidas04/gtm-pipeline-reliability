from gtm.ingest import load_accounts

HEADER = 'company_name,website,country,employee_count,signal_type,signal_text,signal_date'


def write_csv(tmp_path, rows):
    path = tmp_path / 'accounts.csv'
    path.write_text('\n'.join([HEADER, *rows]) + '\n', encoding='utf-8')
    return str(path)


def test_variants_merge_into_one_account(tmp_path):
    path = write_csv(tmp_path, [
        'Acme,https://www.acme.com,DE,10,hiring,Hiring,2026-12-01',
        'Acme,ACME.com,DE,10,funding,Raised,2026-12-02',
    ])
    accounts, report = load_accounts(path)
    assert len(accounts) == 1
    assert len(accounts[0]['signals']) == 2
    assert report.duplicates_merged == 1


def test_bad_rows_are_rejected_and_counted(tmp_path):
    path = write_csv(tmp_path, [
        'NoSite,,DE,10,news,x,2026-12-01',
        'BadDate,bad.com,DE,10,news,x,not-a-date',
    ])
    accounts, report = load_accounts(path)
    assert accounts == []
    assert report.rejected_reasons == {'missing_website': 1, 'bad_date': 1}


def test_bad_employee_count_is_repaired(tmp_path):
    path = write_csv(tmp_path, ['Messy,messy.com,DE,abc,news,x,2026-12-01'])
    accounts, report = load_accounts(path)
    assert accounts[0]['employee_count'] == 0
    assert report.fields_repaired == 1