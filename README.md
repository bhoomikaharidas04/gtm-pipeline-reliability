from pathlib import Path

readme = r'''# GTM Pipeline Reliability Engine

A Python-based GTM pipeline that turns company signals from a CSV into scored account records, generates AI-assisted briefs for high-priority accounts, syncs companies to HubSpot, and sends a run summary to Slack.

The project demonstrates practical pipeline reliability patterns: input validation, domain normalization, duplicate merging, configurable scoring, idempotent database writes, retry handling, and run-level audit records.

## How it works

1. Reads company and signal data from `data/sample_accounts.csv`.
2. Normalizes website values into domains and creates a stable account key for each domain.
3. Rejects rows with a missing website or invalid ISO-format signal date, merges duplicate domains, and repairs invalid employee counts to `0`.
4. Scores each account using the rules in `config/scoring.yaml`.
5. Upserts account data into SQLite.
6. Generates a Gemini brief for hot accounts when `GEMINI_API_KEY` is configured.
7. Syncs each account to HubSpot when `HUBSPOT_TOKEN` is configured; otherwise, it uses a local fake CRM that simulates transient failures.
8. Retries transient CRM errors, records sync failures, and builds a Slack summary. If no Slack webhook is configured, the summary is printed to the console.

## Architecture

```mermaid
flowchart TD
    A[CSV account signals] --> B[Normalize domains and validate rows]
    B --> C[Merge duplicate accounts]
    C --> D[Score using YAML configuration]
    D --> E[SQLite account upsert]
    D --> F{Hot account?}
    F -- Yes --> G[Gemini account brief]
    F -- No --> H[CRM upsert]
    G --> H
    H --> I[HubSpot or FakeCRM]
    I --> J[Retry transient errors]
    J --> K[Store run and sync-error audit]
    K --> L[Slack summary or console output]
```

## Tech stack

- Python 3.10+
- SQLite
- PyYAML
- Google Gemini API (`google-genai`)
- HubSpot CRM API
- Slack Incoming Webhooks
- Requests and python-dotenv
- pytest
- GitHub Actions

## Project structure

```text
gtm-pipeline-reliability/
├── .github/
│   └── workflows/
│       └── run.yaml
├── config/
│   └── scoring.yaml
├── data/
│   └── sample_accounts.csv
├── src/
│   └── gtm/
│       ├── alert.py
│       ├── brief.py
│       ├── cli.py
│       ├── crm_client.py
│       ├── db.py
│       ├── hubspot_client.py
│       ├── ingest.py
│       ├── normalize.py
│       ├── pipeline.py
│       ├── retry.py
│       └── scoring.py
├── tests/
├── .env.example
├── .gitignore
└── pyproject.toml
```

## Getting started

### Requirements

- Python 3.10 or later
- pip

### 1. Clone the repository

```bash
git clone <your-repository-url>
cd gtm-pipeline-reliability
```

### 2. Create and activate a virtual environment

**Windows PowerShell**

```powershell
py -3.10 -m venv .venv
.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install the project

```bash
python -m pip install --upgrade pip
pip install -e .
```

### 4. Configure integrations

Copy `.env.example` to `.env` and fill in the credentials for the integrations you want to enable.

```dotenv
GEMINI_API_KEY=your_gemini_api_key
HUBSPOT_TOKEN=your_hubspot_private_app_token
SLACK_WEBHOOK_URL=your_slack_incoming_webhook_url
```

All three integrations are optional for a local run:

| Environment variable | Enables | When omitted |
|---|---|---|
| `GEMINI_API_KEY` | Gemini account briefs | Brief generation is skipped |
| `HUBSPOT_TOKEN` | HubSpot company search/create/update | The CLI uses `FakeCRM` with a 20% simulated transient-failure rate |
| `SLACK_WEBHOOK_URL` | Slack run summary | The summary is printed to the console |

Keep `.env` private. Never commit API keys, access tokens, or webhook URLs.

### 5. Run the tests

```bash
pytest
```

The test suite contains **32 test functions across nine test files**. It covers normalization, ingestion, scoring, database upserts, brief parsing, HubSpot error handling, retry behavior, pipeline reruns, and alert formatting.

### 6. Run the pipeline

```bash
python -m gtm.cli
```

The CLI loads environment variables from `.env`, connects to `data/gtm.db`, reads `data/sample_accounts.csv`, scores and stores the accounts, performs CRM upserts, and sends or prints a summary.

The first run creates account records. Subsequent runs update the existing records for matching domains rather than inserting duplicates. CRM sync failures are recorded and reflected in the run status.

## Account scoring

Scoring rules are stored in `config/scoring.yaml`, so weights and thresholds can be adjusted without changing the scoring code.

### Current scoring rules

| Signal or attribute | Rule | Points |
|---|---|---:|
| Signal type | Hiring | +30 |
| Signal type | Funding | +25 |
| Signal type | Expansion | +20 |
| Signal type | News | +5 |
| Keyword | `engineer` | +10 |
| Keyword | `devops` | +10 |
| Keyword | `expansion` | +10 |
| Signal recency | Newest eligible signal is within 30 days | +10 |
| Employee count | Between 20 and 500, inclusive | +15 |
| Country | `DE` | +5 |
| Country | `UK` | +5 |

An account is marked **hot** when its score is **40 or higher**.

Signals older than the configured `max_signal_age_days` value (currently 90 days) are excluded from signal-type, keyword, and recency scoring. The implementation scores each distinct signal type once per account, checks configured keywords against the combined text of eligible signals, and applies the company-fit and country rules.

These are example qualification weights for this project, not universal sales qualification criteria.

## Reliability features

### Domain normalization and stable account keys

Website values are normalized before deduplication. For example, `https://www.Acme.com/about` and `acme.com` resolve to the same domain. A SHA-256-derived key is generated from the normalized domain, so domain variants map to the same account identity.

### Data quality checks

The ingestion step:
- Rejects rows with a missing or unusable website.
- Rejects rows with a `signal_date` that cannot be parsed using Python's ISO date format.
- Merges multiple rows for the same normalized domain and retains their signals.
- Converts an invalid `employee_count` value to `0` and records the repair in the quality report.

### Idempotent SQLite persistence

Account records use `account_key` as the primary key. Reprocessing an existing account updates the record instead of creating a duplicate.

The database schema includes:

- `accounts` — normalized account details, score, scoring reasons, hot-account flag, generated brief, brief confidence, and timestamps.
- `runs` — run ID, start/end times, status, and processing/sync counts.
- `sync_errors` — account-level CRM errors associated with a run.

### Retry and CRM error handling

The HubSpot client treats HTTP 429 responses, HTTP 5xx responses, connection errors, and timeouts as transient failures. Other HTTP 4xx responses are treated as permanent failures and are not retried.

Transient failures are retried for up to five attempts using exponential backoff and jitter. If HubSpot supplies a numeric `Retry-After` header, that value is used as the retry delay before jitter is added.

HubSpot upserts search for a company using its normalized domain. A matching company is updated; otherwise, a new company is created.

### Gemini brief generation

For hot accounts, the pipeline can send structured account facts to Gemini. The prompt instructs the model to use only the supplied facts and return a JSON object with:
- `brief` — a short, two-to-three-sentence explanation of why a sales representative should call the account.
- `confidence` — `high`, `medium`, or `low`.

The response is parsed and validated. If the API call or parsing fails, the code returns the fallback brief `No brief generated.` with low confidence. Brief generation is skipped entirely when `GEMINI_API_KEY` is not configured.

The configured model in the current code is `gemini-3.5-flash-lite`.

### Slack run summary

The alert module builds a message containing the number of synced and failed accounts and the top accounts by score. It uses a generated brief when available, otherwise it falls back to the stored scoring reasons.

If `SLACK_WEBHOOK_URL` is missing, the message is printed to the console.

## Sample data

The sample CSV contains eight input rows. It includes multiple signals for the same company domain, a row with a missing website, an invalid employee-count value, and a company with a signal date that can be excluded by the configured signal-age limit.

The ingestion quality report and final account counts are calculated from the CSV at runtime; they are not hard-coded in the pipeline.

## Automated execution with GitHub Actions

The workflow is defined in `.github/workflows/run.yaml`.

- Runs daily at **07:00 UTC**.
- Supports manual execution through `workflow_dispatch`.
- Uses GitHub-hosted Ubuntu runners and Python 3.12.
- Installs the project, runs `pytest`, and then executes `python -m gtm.cli`.
- Reads `GEMINI_API_KEY`, `HUBSPOT_TOKEN`, and `SLACK_WEBHOOK_URL` from GitHub Actions repository secrets.

Add the required secrets in the repository settings to enable the external integrations in scheduled runs.

**Database persistence:** GitHub-hosted runners are temporary. The SQLite database created during a scheduled run is not automatically available to the next run. Use a persistent database or explicitly configure artifact/database persistence if account history must carry over between scheduled executions.

## Tests

There are 32 test functions across nine test files:

| Test file | Coverage |
|---|---|
| `test_alert.py` | Summary content and fallback to scoring reasons |
| `test_brief.py` | Valid and code-fenced JSON, invalid confidence, fallback, successful output |
| `test_db.py` | Insert/upsert behavior and run audit records |
| `test_hubspot.py` | 429/5xx transient errors, 4xx permanent errors, empty successful responses |
| `test_ingest.py` | Duplicate merging, rejected rows, employee-count repair |
| `test_normalize.py` | Domain variants and stable account keys |
| `test_pipeline.py` | Duplicate-free reruns and recovery from simulated failures |
| `test_retry.py` | Recovery, max attempts, permanent errors, exponential backoff |
| `test_scoring.py` | Hot/weak accounts, unknown signal types, stale signals, configurable age limit |

Run `pytest` to execute the suite and see the result for your environment. The test count describes the test functions present in this repository; it is not a claim that the tests have been run successfully in every environment.

## Current limitations

- Input currently comes from a static CSV; live signal collection and incremental ingestion are not implemented.
- SQLite is used for local persistence. The scheduled GitHub Actions workflow does not persist the database between runs.
- HubSpot matching uses a search-then-create/update sequence. Search indexing delays or concurrent runs could still lead to duplicate company creation.
- Gemini briefs are generated for hot accounts on each run when the API is configured; there is no caching or freshness check.
- The local `FakeCRM` is a test double for development and recovery testing, not a production CRM integration.
- The current workflow runs tests and the pipeline on a schedule but does not include a separate monitoring or metrics service.

## Potential next improvements

- Move account and run storage to PostgreSQL or another persistent database.
- Add incremental ingestion from live company-signal sources.
- Cache generated briefs and regenerate them only when account signals change.
- Add CRM batch operations and more explicit rate-limit coordination.
- Persist HubSpot company IDs to reduce repeated search calls.
- Add pipeline health metrics and failure notifications.

## Security and repository hygiene

Before publishing the repository:

- Keep `.env` out of version control. The `.gitignore` in this project excludes it, but verify it has not already been committed.
- If a real credential was ever committed, revoke and rotate it; deleting the file from the latest commit is not sufficient to invalidate an exposed secret.
- Do not include `.venv/`, `.git/`, `.pytest_cache/`, `*.db`, or generated `*.egg-info/` files in a source ZIP unless there is a specific reason.
- Store GitHub Actions credentials as repository secrets.

## License

No license file is present in the project. Add a `LICENSE` file if you intend to publish the code for reuse.
'''
out = Path("/mnt/data/README.md")
out.write_text(readme, encoding="utf-8")
print(f"Created updated README: {out} ({out.stat().st_size:,} bytes)")
