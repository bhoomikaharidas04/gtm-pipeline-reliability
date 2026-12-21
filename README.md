<div align="center">

# GTM Pipeline Reliability Engine

**From raw company signals to prioritized, CRM-ready accounts.**

A Python pipeline that discovers B2B leads from web searches, checks every source, scores accounts with explainable rules, writes short AI briefs for the hottest ones, syncs records to HubSpot, and reports each run in Slack.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Database](https://img.shields.io/badge/Database-SQLite%20%7C%20PostgreSQL-003B57?logo=postgresql&logoColor=white)
![Gemini](https://img.shields.io/badge/AI-Gemini-8E75B2)
![HubSpot](https://img.shields.io/badge/CRM-HubSpot-FF7A59?logo=hubspot&logoColor=white)
![FastAPI](https://img.shields.io/badge/Webhook-FastAPI-009688?logo=fastapi&logoColor=white)

</div>

---

## Overview

A sales team does not need a list of companies. It needs to know **which account to call today, and why**.

This project answers that question end to end. It finds companies showing buying signals (hiring, funding, expansion, compliance activity), cleans and deduplicates them, scores them with rules you can read, explains the best ones in plain language, and puts them in the CRM.

The focus is not just moving data between tools. It is making the pipeline **repeatable, observable, and resilient**: safe to run twice, able to recover from API failures, and unwilling to guess.

## What it does

| Capability | What happens |
|---|---|
| **Lead discovery** | Runs configurable web searches (SerpApi), has Gemini propose companies, then rejects any candidate whose source links or company domain cannot be verified against the search results. |
| **Quality rules** | Skips leads with no verified domain, a "not a fit" verdict, low confidence, or no evidence. Normalizes countries and records every skip reason. |
| **Normalization** | Standardizes website domains and merges duplicate companies into one account. |
| **Enrichment** | Looks up an unknown employee count from the company domain (Apollo first, Exa as fallback). Answers are cached, spend is capped per run, and a failed lookup leaves the count unknown. |
| **Scoring** | Applies configurable signal, keyword, recency, size and country rules. Every score comes with its reasons. |
| **AI briefs** | For hot accounts only, Gemini writes a short call brief from **fresh signals only**, with today's date supplied, and the output is validated. |
| **CRM sync** | Searches HubSpot by domain, then creates or updates the company without overwriting data people entered. |
| **Failure recovery** | Retries transient errors with backoff, records permanent ones, and never fails the whole run over one account. |
| **Run reporting** | Posts one Slack summary per run, listing only that run's hot accounts. |
| **Inbound webhook** | Accepts leads from a web form, scores them and syncs them the same way. |

## Architecture

```mermaid
flowchart LR
    A[SerpApi searches] --> B[Gemini extraction]
    B --> C[Check sources and domains]
    C --> D[Quality rules]
    D --> E[Normalize and dedupe]
    W[Inbound webhook] --> G
    E --> F[Enrich employee count]
    F --> G[Score with YAML rules]
    G --> H[(SQLite or PostgreSQL)]
    H --> I[Gemini brief for hot accounts]
    I --> J[HubSpot sync with retry]
    J --> K[Slack run summary]
```

## How the pipeline works

### 1. Discover leads

`python -m gtm.lead_generation` reads the searches in `config/lead_searches.yaml`, collects results through SerpApi, and asks Gemini to propose companies as structured JSON. Plain code then checks the AI's work:

- Every cited source URL must be one of the search results that was actually returned.
- The company's website must match the company, and job boards or social pages do not count as a company website.
- The signal type must be one the project knows.

Leads that pass are written to `outputs/leads.json` and an Excel workbook. Candidates that cannot be verified are kept separately as *unresolved* or *rejected*, with a reason. Search results are cached, so `--reuse-cache` re-runs the AI step without new searches.

### 2. Apply quality rules

`python -m gtm.leads_to_accounts` turns validated leads into pipeline input (`data/discovered_accounts.csv`). A lead is skipped if it has no domain, is marked `not_fit`, has low confidence, or has no evidence. It also:

- converts a clear single country to a two-letter code, and leaves regions or lists blank,
- uses the discovery day as the signal date when the source gave none, and counts how many were estimated,
- sets the employee count to `0`, which means unknown.

Every run prints how many leads were read, kept and skipped, and why.

### 3. Normalize and deduplicate

Websites are reduced to a domain (`https://www.Acme.com/about` becomes `acme.com`). The account key is a hash of that domain, so every variant of a company's website resolves to the same account.

### 4. Enrich the employee count

If an account's count is `0`, the pipeline asks Apollo for an estimate by domain, then Exa. An Exa result is trusted only if its site matches the company's domain. Answers are saved in the database, "nobody knows" is remembered for 30 days, failed calls are not remembered as "nobody knows", a provider with a permanent error such as a bad key is skipped for the rest of the run, and lookups per run are capped (`ENRICHMENT_MAX_LOOKUPS`, default 20). Any failure leaves the count unknown. The pipeline never guesses.

### 5. Score accounts

Scoring rules live in `config/scoring.yaml`, so weights and thresholds change without touching code.

| Signal or attribute | Rule | Points |
|---|---|---:|
| Signal type | Hiring | +20 |
| Signal type | Funding | +25 |
| Signal type | Expansion | +20 |
| Signal type | Compliance | +25 |
| Signal type | News | +5 |
| Signal type | Inbound lead | +40 |
| Keywords | `security`, `compliance`, `grc` | +15 each |
| Keywords | `devops`, `infrastructure` | +10 each |
| Keywords | `engineer`, `expansion` | +8 each |
| Signal recency | Newest eligible signal within 30 days | +10 |
| Employee count | 20 to 500, inclusive | +15 |
| Country | DE, UK, FR, NL, IE, SE | +5 |

An account is **hot** at a score of **40 or higher**. Signals older than `max_signal_age_days` (90) or dated in the future are ignored for scoring. Each distinct signal type counts once per account, and keywords are matched against the combined text of eligible signals.

*These are demonstration rules, not universal sales qualification criteria.*

### 6. Generate AI briefs

For hot accounts, Gemini receives structured facts and returns JSON with a short `brief` and a `confidence` of `high`, `medium` or `low`. Rules that keep it honest:

- It only sees **fresh** signals. The full history stays in the database.
- It is told today's date and instructed to state when an event happened and never to describe an older event as happening now.
- The reply is validated. A failed call or a malformed reply becomes `No brief generated.` with low confidence.
- Slack labels low-confidence briefs.

### 7. Sync to HubSpot

The client searches HubSpot by domain. If the company exists, only a known employee count is updated. If not, the company is created with name, domain, employee count and the brief as its description. The rules that protect what people have entered:

- `name` and `description` are sent only when a company is created.
- An unknown employee count (`0`) is never sent.
- A 200 response that is not valid JSON is treated as a permanent error instead of crashing the run.

### 8. Retry and report

HTTP 429, HTTP 5xx, connection errors and timeouts are treated as transient. They are retried up to five times with exponential backoff and jitter, honoring a numeric `Retry-After` header when supplied. Other 4xx errors are permanent and are recorded without retrying.

Run outcomes and per-account sync errors are stored in the database. At the end of a run, one Slack summary lists the run ID, how many accounts were processed, how many were new or updated, sync success and failure counts, and **only that run's hot accounts**. A crash sends its own alert.

### 9. Accept inbound leads (webhook)

`uvicorn gtm.webhook:app` serves `POST /webhooks/inbound-lead`. It requires an `X-Webhook-Secret` header, validates the payload, finds the company's domain from the website or work email (free-mail addresses are refused), turns a headcount range such as `26-50` into a single number for scoring, adds an `inbound_lead` signal, scores the account, and syncs it in the background. Sending the same lead twice still leaves one account.

## Reliability decisions

- **Stable identity:** account keys are derived from the normalized domain.
- **Idempotent writes:** `account_key` is the primary key and writes are upserts, so a re-run updates instead of duplicating.
- **History is kept:** every signal is stored. Only scoring and briefs apply the freshness window.
- **Evidence before AI output is trusted:** source links and domains are verified in code.
- **Unknown stays unknown:** missing headcounts and dates are never invented. Estimates are counted and reported.
- **Bounded retries and bounded spend:** transient failures retry a fixed number of times, and paid lookups are capped.
- **Auditable runs:** run results and sync errors are recorded and summarized per run.
- **Safe demos:** `--dry-run` uses a throwaway database and a fake CRM and sends no Slack message.

## Run it locally

### Requirements

- Python 3.10 or later
- pip

### 1. Clone and install

```bash
git clone https://github.com/bhoomikaharidas04/gtm-pipeline-reliability.git
cd gtm-pipeline-reliability
python -m venv .venv
```

Activate the environment (`.venv\Scripts\Activate.ps1` on Windows PowerShell, `source .venv/bin/activate` on macOS or Linux), then:

```bash
pip install -e .
```

### 2. Configure integrations

Copy `.env.example` to `.env` and fill in what you need. Everything is optional except where noted.

| Variable | Purpose | If omitted |
|---|---|---|
| `GEMINI_API_KEY` | Lead extraction and account briefs | Discovery cannot run. Briefs are skipped. |
| `SERPAPI_API_KEY` | Fresh web searches for discovery | Use `--reuse-cache`. |
| `DATABASE_URL` | PostgreSQL connection string | SQLite file at `data/gtm.db`. |
| `HUBSPOT_TOKEN` | HubSpot company search, create and update | A fake CRM that simulates failures is used. |
| `SLACK_WEBHOOK_URL` | Slack run summary | The summary is printed. |
| `WEBHOOK_SECRET` | Shared secret for the inbound webhook | The webhook rejects every request. |
| `APOLLO_API_KEY`, `EXA_API_KEY` | Employee-count enrichment | Enrichment is skipped. |
| `ENRICHMENT_MAX_LOOKUPS` | Lookups allowed per run | 20. |

Keep `.env` private. Never commit keys, tokens or webhook URLs.

### 3. Run the tests

```bash
pytest
```

### 4. Try the demo safely

`data/sample_accounts.csv` contains made-up companies chosen to exercise duplicates, bad dates and a bad employee count. A dry run touches nothing:

```bash
python -m gtm.cli data/sample_accounts.csv --dry-run
```

It prints the per-run summary. No database, CRM or Slack message is used. If `GEMINI_API_KEY` is set, it still calls Gemini.

### 5. Run the real pipeline

```bash
python -m gtm.lead_generation --results-per-query 3
python -m gtm.leads_to_accounts
python -m gtm.cli data/discovered_accounts.csv
```

Use a HubSpot test account first. With `HUBSPOT_TOKEN` set, this writes real records.

### 6. Run the webhook

```bash
uvicorn gtm.webhook:app --reload
```

Interactive API docs are at `http://127.0.0.1:8000/docs`. To send a test lead (PowerShell):

```powershell
$headers = @{ 'X-Webhook-Secret' = 'your-secret' }
$body = @{ company_name = 'Acme'; email = 'jo@acme.io'; country = 'Germany'; headcount = '26-50' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/webhooks/inbound-lead -Headers $headers -ContentType 'application/json' -Body $body
```

A valid request returns `202` with the account key and score. A wrong secret returns `401`, and a lead with no company website or work email returns `422`.

## Testing

The suite has **73 test functions across 17 test files** as of this writing. Run `pytest` for the current result in your environment.

| Area | What the tests cover |
|---|---|
| Ingest and normalization | Domain variants, duplicate merging, rejected rows, bad employee counts. |
| Scoring | Hot and weak accounts, unknown signal types, stale and future signals, window edges. |
| Stale signals | Old and future signals never reach the brief, fresh ones do, full history stays in the database. |
| Database | Upserts, run audit records, one account per key. |
| Pipeline | Re-running creates no duplicates, and accounts recover from simulated CRM failures. |
| Retry | Recovery, maximum attempts, permanent errors not retried, backoff growth. |
| HubSpot | Error mapping, creating versus updating, name and description never overwritten, non-JSON responses. |
| Briefs | Valid and fenced JSON, bad confidence values, fallback on failure. |
| Lead discovery | Made-up source URLs rejected, job boards rejected as company sites, duplicates merged. |
| Quality rules | Country codes, skip reasons, estimated dates. |
| Enrichment | Apollo and Exa parsing, domain matching, caching, spend cap, provider failure handling. |
| Slack summary | Only the current run's accounts are listed, low-confidence briefs are labelled. |
| Webhook | Secret required, duplicate leads, free email refused, headcount ranges. |

All external services are replaced by test doubles, so the tests need no keys and make no network calls.

## Scheduled execution

The GitHub Actions workflow in `.github/workflows/run.yaml` runs every **Monday at 07:00 UTC** and can also be started by hand. It installs the project, runs `pytest`, and then runs discovery, the quality rules and the pipeline. Tests also run on every push.

Add these repository secrets: `GEMINI_API_KEY`, `SERPAPI_API_KEY`, `DATABASE_URL`, `HUBSPOT_TOKEN`, `SLACK_WEBHOOK_URL`, `APOLLO_API_KEY` and `EXA_API_KEY`.

> **Persistence:** GitHub-hosted runners are temporary, so scheduled runs need a hosted PostgreSQL database (`DATABASE_URL`) to remember accounts between runs.
>
> **Writes to HubSpot:** a scheduled run syncs to whatever account `HUBSPOT_TOKEN` belongs to. Use a test account until you trust the results.

## Project structure

```text
gtm-pipeline-reliability/
├── .github/workflows/run.yaml
├── config/
│   ├── lead_searches.yaml
│   └── scoring.yaml
├── data/
│   └── sample_accounts.csv
├── src/gtm/
│   ├── alert.py              Slack summary
│   ├── brief.py              Gemini briefs
│   ├── cli.py                Pipeline entry point
│   ├── crm_client.py         Fake CRM for tests and demos
│   ├── db.py                 SQLite and PostgreSQL storage
│   ├── enrichment.py         Apollo and Exa employee-count lookup
│   ├── hubspot_client.py     HubSpot client
│   ├── ingest.py             CSV loading and data-quality report
│   ├── lead_generation.py    Search, extraction and verification
│   ├── leads_to_accounts.py  Quality rules for discovered leads
│   ├── normalize.py          Domains and account keys
│   ├── pipeline.py           Orchestration
│   ├── retry.py              Retry with backoff
│   ├── scoring.py            Rules-based scoring
│   └── webhook.py            Inbound lead endpoint
├── tests/
├── .env.example
├── pyproject.toml
├── LICENSE
└── README.md
```

## Current limitations

- Lead quality depends on what the web searches return. No person reviews each lead, so the source checks, the confidence filter and the scoring rules decide.
- Employee counts from data providers are estimates, and some companies have none. Signal dates are estimated from the discovery day when a source gives none.
- All qualified accounts are synced to HubSpot, not only hot ones.
- HubSpot matching is a search followed by a create or update. A search that lags behind a write, or a timeout during creation, could still produce a duplicate. Storing HubSpot's company ID would remove this.
- HubSpot does not receive country, score or signal details. Only name, domain, employee count and the brief are sent.
- Briefs are regenerated on every run for hot accounts, so their wording changes.
- The webhook retries its CRM sync within a request but does not queue failures for later, and it is not deployed publicly.
- There is no separate monitoring or metrics service.

## Possible next improvements

- Keep each signal's source link so Slack can show where it came from.
- Store HubSpot company IDs and update by ID.
- Skip regenerating a brief when an account's signals have not changed.
- Track how scores change over time.
- Sync only hot accounts to the CRM, and add a dry-run flag to the discovery step.
- Deploy the webhook and add migrations for the database schema.

## Security

- Keys live in `.env`, which is ignored by Git. Check that no key was ever committed, and if one was, revoke and replace it. Deleting the file in a later commit does not remove it from history.
- Do not include `.env`, `.venv/`, `.git/` or `*.db` files in zip files you share.
- The webhook compares its secret in constant time and rejects every request if no secret is configured.
- Store credentials for scheduled runs as GitHub repository secrets.

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.
