<div align="center">

# GTM Pipeline Reliability Engine

**From raw company signals to prioritized, CRM-ready accounts.**

A Python GTM pipeline that validates and deduplicates company data, scores accounts, generates AI-assisted briefs, syncs records to HubSpot, and reports execution results through Slack.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white)
![Gemini](https://img.shields.io/badge/AI-Gemini-8E75B2)
![HubSpot](https://img.shields.io/badge/CRM-HubSpot-FF7A59?logo=hubspot&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-32%20functions-informational)

</div>

---

## Overview

Sales teams need more than a list of companies. They need clean account data, a way to prioritize opportunities, and context that helps them decide who to contact.

The **GTM Pipeline Reliability Engine** demonstrates that workflow end to end. It takes company signals from a CSV and turns them into scored account records, with optional Gemini briefs, HubSpot synchronization, and Slack reporting.

The focus is not just moving data between tools. It is making the pipeline **repeatable, observable, and resilient to common data and API failures**.

## What it does

| Capability | What happens |
|---|---|
| **Data ingestion** | Reads company and signal records from a CSV and validates required fields. |
| **Normalization** | Standardizes website domains and merges duplicate company records. |
| **Account scoring** | Applies configurable signal, keyword, recency, employee-count, and country rules. |
| **AI account briefs** | Uses Gemini to create short call-context briefs for hot accounts. |
| **CRM synchronization** | Searches HubSpot by normalized domain, then updates or creates a company. |
| **Failure recovery** | Retries transient CRM errors and records sync failures. |
| **Run reporting** | Sends a summary to Slack or prints it to the console. |

## Architecture

```mermaid
flowchart TD
    A["Company signals CSV"] --> B["Validate & normalize"]
    B --> C["Merge duplicate domains"]
    C --> D["Score accounts<br/>YAML rules"]
    D --> E[("SQLite")]
    D --> F{"Hot account?"}
    F -- Yes --> G["Gemini brief"]
    F -- No --> H["CRM sync"]
    G --> H
    H --> I["HubSpot / FakeCRM"]
    I --> J["Retry transient failures"]
    J --> K["Run & error audit"]
    K --> L["Slack summary / console"]
```

## Tech stack

- **Language:** Python 3.10+
- **Database:** SQLite
- **Configuration:** YAML, `python-dotenv`
- **AI:** Google Gemini API (`google-genai`)
- **CRM:** HubSpot CRM API
- **Notifications:** Slack Incoming Webhooks
- **HTTP:** Requests
- **Testing:** pytest
- **Automation:** GitHub Actions

## How the pipeline works

### 1. Ingest and clean

The pipeline reads `data/sample_accounts.csv`, then:

- Rejects records with a missing or unusable website.
- Rejects records with a `signal_date` that cannot be parsed as an ISO date.
- Normalizes website values into domains.
- Merges records that resolve to the same domain, retaining their signals.
- Repairs invalid `employee_count` values by setting them to `0` and recording the repair.

A SHA-256-derived account key is generated from the normalized domain. This gives domain variants a consistent account identity.

### 2. Score accounts

Scoring rules live in `config/scoring.yaml`, so weights and thresholds can be changed without modifying the scoring implementation.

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
| Employee count | 20–500, inclusive | +15 |
| Country | `DE` | +5 |
| Country | `UK` | +5 |

An account is classified as **hot** at a score of **40 or higher**.

Signals older than `max_signal_age_days` (currently 90 days) are excluded from signal-type, keyword, and recency scoring. Each distinct signal type is counted once per account; configured keywords are checked against the combined text of eligible signals.

*These are project demonstration rules, not universal sales qualification criteria.*

### 3. Generate AI-assisted briefs

For hot accounts, the pipeline can send structured account facts to Gemini.

The model is asked to return JSON containing:

- `brief` — a two-to-three-sentence explanation of why a sales representative should call the account.
- `confidence` — `high`, `medium`, or `low`.

The response is parsed and validated. If the API call or parsing fails, the fallback is `No brief generated.` with low confidence. Brief generation is skipped when `GEMINI_API_KEY` is not configured.

**Configured model:** `gemini-3.5-flash-lite`

### 4. Sync to the CRM

When `HUBSPOT_TOKEN` is configured, the pipeline searches HubSpot for a company using its normalized domain:

- If a match exists, the company is updated.
- If no match exists, a new company is created.

Without a HubSpot token, the CLI uses `FakeCRM`, a local test double that simulates transient failures with a 20% failure rate.

### 5. Retry and report

The HubSpot client treats HTTP 429, HTTP 5xx, connection errors, and timeouts as transient. Other HTTP 4xx errors are treated as permanent and are not retried.

Transient failures are retried for up to five attempts using exponential backoff and jitter. A numeric `Retry-After` header is used when HubSpot supplies one, with jitter added.

The pipeline records run information and CRM sync errors in SQLite. It then builds a summary containing synced and failed account counts and the top-scoring accounts. The summary is sent to Slack when `SLACK_WEBHOOK_URL` is configured; otherwise, it is printed to the console.

## Reliability decisions

A few implementation choices are central to the project:

- **Stable identity:** normalized domains are used to derive account keys.
- **Idempotent writes:** SQLite uses `account_key` as the account primary key, so reruns update existing records instead of inserting duplicates.
- **Configurable scoring:** scoring weights and thresholds are kept outside the Python implementation.
- **Bounded retries:** transient API failures are retried, while permanent client errors are not.
- **Auditability:** run outcomes and account-level sync errors are stored for inspection.
- **Graceful local execution:** Gemini, HubSpot, and Slack integrations can be omitted when running locally.

## Run it locally

### Requirements

- Python 3.10 or later
- pip

### 1. Clone the repository

```bash
git clone <your-repository-url>
cd gtm-pipeline-reliability
```

### 2. Create a virtual environment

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

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -e .
```

### 4. Configure integrations

Copy `.env.example` to `.env` and add the credentials for the integrations you want to use:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
HUBSPOT_TOKEN=your_hubspot_private_app_token
SLACK_WEBHOOK_URL=your_slack_incoming_webhook_url
```

All three integrations are optional for a local run:

| Variable | Purpose | If omitted |
|---|---|---|
| `GEMINI_API_KEY` | Gemini account briefs | Brief generation is skipped. |
| `HUBSPOT_TOKEN` | HubSpot company search/create/update | The CLI uses `FakeCRM`. |
| `SLACK_WEBHOOK_URL` | Slack run summary | The summary is printed to the console. |

Keep `.env` private. Never commit API keys, access tokens, or webhook URLs.

### 5. Run the tests

```bash
pytest
```

The repository contains **32 test functions across nine test files**. See [Testing](#testing) for the coverage breakdown.

### 6. Run the pipeline

```bash
python -m gtm.cli
```

The CLI loads environment variables from `.env`, reads `data/sample_accounts.csv`, and connects to `data/gtm.db`. It scores and stores accounts, performs the configured CRM upserts, and sends or prints a run summary.

The first run creates account records. Subsequent runs update records with matching domains rather than inserting duplicates. CRM sync failures are recorded and reflected in the run status.

## Sample input

The included `data/sample_accounts.csv` contains eight input rows. It is designed to exercise multiple pipeline behaviors, including:

- Multiple signals for the same company domain.
- A row with a missing website.
- An invalid employee-count value.
- A signal date that can fall outside the configured signal-age limit.

The quality report and final account counts are calculated at runtime rather than hard-coded.

## Testing

There are **32 test functions across nine test files**:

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

Run `pytest` to see the result in your environment. The test count describes the test functions present in the repository; it is not a claim that the suite has passed in every environment.

## Scheduled execution

The GitHub Actions workflow is defined in `.github/workflows/run.yaml`.

- Runs daily at **07:00 UTC**.
- Supports manual execution through `workflow_dispatch`.
- Uses GitHub-hosted Ubuntu runners and Python 3.12.
- Installs the project, runs `pytest`, and then executes `python -m gtm.cli`.
- Reads `GEMINI_API_KEY`, `HUBSPOT_TOKEN`, and `SLACK_WEBHOOK_URL` from repository secrets.

Add the required secrets in the repository settings to enable external integrations during scheduled runs.

> **Database persistence:** GitHub-hosted runners are temporary. The SQLite database created during a scheduled run is not automatically available to the next run. Use a persistent database or configure database/artifact persistence if account history must carry over between runs.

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

## Current limitations

- Input comes from a static CSV; live signal collection and incremental ingestion are not implemented.
- SQLite is used for local persistence. The scheduled GitHub Actions workflow does not persist the database between runs.
- HubSpot matching uses a search-then-create/update sequence. Search indexing delays or concurrent runs could still lead to duplicate company creation.
- Gemini briefs are generated for hot accounts on each run when the API is configured; there is no caching or freshness check.
- `FakeCRM` is a local test double for development and recovery testing, not a production CRM integration.
- The workflow runs tests and the pipeline on a schedule but does not include a separate monitoring or metrics service.

## Potential next improvements

- Move account and run storage to PostgreSQL or another persistent database.
- Add incremental ingestion from live company-signal sources.
- Cache generated briefs and regenerate them only when account signals change.
- Add CRM batch operations and more explicit rate-limit coordination.
- Persist HubSpot company IDs to reduce repeated search calls.
- Add pipeline health metrics and failure notifications.

## Security checklist

Before publishing the repository:

- Keep `.env` out of version control. The project's `.gitignore` excludes it, but verify it has not already been committed.
- If a real credential was committed, revoke and rotate it. Deleting the file from the latest commit does not invalidate an exposed secret.
- Exclude `.venv/`, `.git/`, `.pytest_cache/`, `*.db`, and generated `*.egg-info/` files from source archives unless there is a specific reason to include them.
- Store GitHub Actions credentials as repository secrets.

## License

This project is licensed under the MIT License.
See the [LICENSE](LICENSE) file for details.
