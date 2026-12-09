
import csv
from dataclasses import dataclass, field
from datetime import date

from gtm.normalize import make_account_key, normalize_domain


@dataclass
class QualityReport:
    rows_read: int = 0
    rows_rejected: int = 0
    rejected_reasons: dict = field(default_factory=dict)
    duplicates_merged: int = 0
    fields_repaired: int = 0

    def reject(self, reason: str) -> None:
        self.rows_rejected += 1
        self.rejected_reasons[reason] = (
            self.rejected_reasons.get(reason, 0) + 1
        )

    def lines(self) -> list[str]:
        reasons = (
            ', '.join(
                f'{k}: {v}' for k, v in self.rejected_reasons.items()
            )
            or 'none'
        )

        return [
            f'Rows read: {self.rows_read}',
            f'Rows rejected: {self.rows_rejected} ({reasons})',
            f'Duplicates merged: {self.duplicates_merged}',
            f'Fields repaired (bad employee_count): {self.fields_repaired}',
        ]


def parse_employee_count(value):
    try:
        return int(value), False
    except (TypeError, ValueError):
        return 0, True


def load_accounts(path: str) -> tuple[list[dict], QualityReport]:
    report = QualityReport()
    accounts: dict[str, dict] = {}

    with open(path, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            report.rows_read += 1

            domain = normalize_domain(row.get('website', ''))

            if not domain:
                report.reject('missing_website')
                continue

            try:
                date.fromisoformat(row.get('signal_date', ''))
            except ValueError:
                report.reject('bad_date')
                continue

            key = make_account_key(domain)

            if key in accounts:
                report.duplicates_merged += 1
            else:
                employees, repaired = parse_employee_count(
                    row.get('employee_count', '')
                )

                if repaired:
                    report.fields_repaired += 1

                accounts[key] = {
                    'account_key': key,
                    'domain': domain,
                    'company_name': row['company_name'].strip(),
                    'country': row['country'].strip(),
                    'employee_count': employees,
                    'signals': [],
                }

            accounts[key]['signals'].append(
                {
                    'type': row['signal_type'].strip(),
                    'text': row['signal_text'].strip(),
                    'date': row['signal_date'].strip(),
                }
            )

    return list(accounts.values()), report


if __name__ == '__main__':
    result, quality = load_accounts('data/sample_accounts.csv')

    for line in quality.lines():
        print(line)

    print(f'Unique accounts: {len(result)}')
