
import argparse
import json
import logging
import os
import random
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import requests
import yaml
from dotenv import load_dotenv
from google import genai
from google.genai import types
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from gtm.normalize import normalize_domain


LOG = logging.getLogger("gtm.lead_generation")
ROOT = Path(__file__).resolve().parents[2]
SERPAPI_URL = "https://serpapi.com/search.json"

DEFAULT_MODEL = "gemini-3.5-flash-lite"
MAX_ATTEMPTS = 3
CACHE_VERSION = 1

SIGNAL_TYPES = {"hiring", "funding", "expansion", "compliance"}
FITS = {"potential_fit", "uncertain", "not_fit"}
CONFIDENCE = {"low", "medium", "high"}

# These websites are platforms, not prospective company domains.
PLATFORMS = {
    "greenhouse.io": "ats",
    "ashbyhq.com": "ats",
    "lever.co": "ats",
    "myworkdayjobs.com": "ats",
    "workday.com": "ats",
    "wellfound.com": "startup_job_board",
    "linkedin.com": "professional_network",
    "remoterocketship.com": "remote_job_aggregator",
    "ycombinator.com": "startup_directory",
    "indeed.com": "general_job_board",
    "glassdoor.com": "general_job_board",
    "ziprecruiter.com": "general_job_board",
}

# Common subdomains that should not be mistaken for company names.
NON_COMPANY_SUBDOMAINS = {
    "www",
    "www2",
    "careers",
    "career",
    "jobs",
    "job",
    "about",
    "blog",
    "support",
    "help",
    "app",
}

# Common legal suffixes and website extensions that are not
# normally part of a company's identifying name.
NAME_SUFFIXES = {
    "inc",
    "incorporated",
    "ltd",
    "limited",
    "llc",
    "gmbh",
    "plc",
    "corp",
    "corporation",
    "sarl",
    "bv",
    "ag",
    "oy",
    "ab",
    "pte",
    "sa",
}

NAME_EXTENSIONS = {
    "ai",
    "com",
    "io",
    "co",
    "net",
    "org",
    "group",
    "tech",
    "app",
    "dev",
}

OUTPUT_COLUMNS = [
    ("Company name", "company_name"),
    ("Company website", "company_website"),
    ("Official website evidence", "official_website_source_url"),
    ("Corporate domain", "domain"),
    ("Careers URL", "careers_url"),
    ("Hiring source", "hiring_source_type"),
    ("Hiring evidence", "hiring_evidence"),
    ("Country", "country"),
    ("Company type", "company_type"),
    ("Signal type", "signal_type"),
    ("Potential fit", "potential_fit"),
    ("Evidence signal", "evidence_signal"),
    ("Evidence summary", "evidence_summary"),
    ("Source URLs", "source_urls"),
    ("Evidence date", "evidence_date"),
    ("Confidence", "confidence"),
    ("Reasoning", "reasoning"),
    ("Verification needed", "verification_needed"),
    ("Lead status", "lead_status"),
]

LEAD_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "leads": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "company_name": {"type": "STRING"},
                    "company_website": {"type": "STRING"},
                    "website": {"type": "STRING"},
                    "domain": {"type": "STRING"},
                    "careers_url": {"type": "STRING"},
                    "hiring_source_type": {"type": "STRING"},
                    "hiring_evidence": {"type": "STRING"},
                    "country": {"type": "STRING"},
                    "company_type": {"type": "STRING"},
                    "signal_type": {"type": "STRING"},
                    "potential_fit": {"type": "STRING"},
                    "evidence_signal": {"type": "STRING"},
                    "evidence_summary": {"type": "STRING"},
                    "source_urls": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                    },
                    "evidence_date": {"type": "STRING"},
                    "confidence": {"type": "STRING"},
                    "reasoning": {"type": "STRING"},
                },
                "required": [
                    "company_name",
                    "signal_type",
                    "evidence_summary",
                    "source_urls",
                ],
            },
        }
    },
    "required": ["leads"],
}

SYSTEM_INSTRUCTION = """
You are a B2B sales research analyst.

Identify potential European B2B SaaS and software companies from
the supplied Google search results.

Do not invent company names, domains, websites, countries, dates,
vacancies or evidence.

Important:
- Identify the employer, not the hiring platform.
- LinkedIn, Wellfound, Greenhouse, Ashby, Lever, Workday,
  Remote Rocketship and Y Combinator Jobs can provide evidence.
- Never use a hiring platform's domain as the company's domain.
- A missing company website or country must not disqualify a
  company if its identity and evidence are credible.
- Use only exact source URLs supplied in the search results.
- Every candidate must have at least one source URL.
- A YC company directory entry alone is not proof of hiring.
- Do not treat compliance software vendors as prospects.
- Do not treat job boards, consultants, publishers or blogs
  as prospective companies.
- If information is uncertain, retain the candidate and mark
  potential_fit as uncertain.
- Return an empty leads array only when no identifiable,
  potentially relevant company exists.

For each candidate, provide:
company_name, company_website, domain, careers_url,
hiring_source_type, hiring_evidence, country, company_type,
signal_type, potential_fit, evidence_signal, evidence_summary,
source_urls, evidence_date, confidence and reasoning.
"""


def load_searches(path):
    """Load search queries from YAML."""
    with open(path, encoding="utf-8") as file:
        data = yaml.safe_load(file) or {}

    searches = data.get("searches", [])

    if not isinstance(searches, list) or not searches:
        raise ValueError("No searches configured")

    clean = []
    names = set()

    for item in searches:
        if not isinstance(item, dict):
            raise ValueError("Each search must be a mapping")

        name = str(item.get("name", "")).strip()
        query = str(item.get("query", "")).strip()
        signal = str(item.get("signal_type", "")).strip().lower()

        if not name or not query:
            raise ValueError("Each search needs a name and query")

        if signal not in SIGNAL_TYPES:
            raise ValueError(f"Invalid signal type: {signal}")

        if name in names:
            raise ValueError(f"Duplicate search name: {name}")

        names.add(name)
        clean.append({
            "name": name,
            "query": query,
            "signal_type": signal,
        })

    return clean


def search_serpapi(
    query,
    api_key,
    num_results=5,
    tbs=None,
    session=None,
):
    """Search Google through SerpApi with retries."""
    if not api_key:
        raise ValueError("SERPAPI_API_KEY is not set")

    if not 1 <= num_results <= 20:
        raise ValueError("num_results must be between 1 and 20")

    client = session or requests.Session()

    params = {
        "engine": "google",
        "q": query,
        "api_key": api_key,
        "num": num_results,
        "google_domain": "google.com",
        "filter": "true",
    }

    if tbs:
        params["tbs"] = tbs

    for attempt in range(MAX_ATTEMPTS):
        try:
            response = client.get(
                SERPAPI_URL,
                params=params,
                timeout=(10, 45),
            )
            response.raise_for_status()
            return response.json()

        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt == MAX_ATTEMPTS - 1:
                raise RuntimeError(f"SerpApi failed: {exc}") from exc

        except requests.HTTPError as exc:
            if response.status_code < 500 and response.status_code != 429:
                raise RuntimeError(f"SerpApi failed: {exc}") from exc

            if attempt == MAX_ATTEMPTS - 1:
                raise RuntimeError(f"SerpApi failed: {exc}") from exc

        delay = min(2 ** attempt + random.random(), 20)
        LOG.warning("SerpApi retry in %.1f seconds", delay)
        time.sleep(delay)

    raise RuntimeError("SerpApi failed after retries")


def _is_http_url(url):
    try:
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and bool(parts.hostname)
    except (ValueError, AttributeError):
        return False


def compact_results(payload, search_name, signal_type, max_results):
    """Keep useful search evidence for Gemini."""
    rows = payload.get("organic_results") or []
    results = []

    if not isinstance(rows, list):
        return results

    for row in rows[:max_results]:
        if not isinstance(row, dict):
            continue

        title = str(row.get("title") or "").strip()
        url = str(row.get("link") or "").strip()
        snippet = str(row.get("snippet") or "").strip()

        if not title or not _is_http_url(url):
            continue

        results.append({
            "search_name": search_name,
            "query_signal_type": signal_type,
            "title": title[:300],
            "url": url,
            "snippet": snippet[:1000],
            "date": str(row.get("date") or "")[:80],
        })

    return results


def _canonical_url(url):
    """Normalize URLs for source verification."""
    try:
        parts = urlsplit(url.strip())

        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return ""

        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            parts.query,
            "",
        ))
    except (ValueError, AttributeError):
        return ""


def _host(url):
    """Return the hostname without www."""
    try:
        host = (urlsplit(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def _is_platform(url):
    """Check whether a URL belongs to a known platform."""
    host = _host(url)
    return any(
        host == domain or host.endswith("." + domain)
        for domain in PLATFORMS
    )


def _source_type(url):
    """Identify known hiring platforms."""
    host = _host(url)

    for domain, source_type in PLATFORMS.items():
        if host == domain or host.endswith("." + domain):
            if domain == "ycombinator.com":
                return (
                    "startup_job_board"
                    if urlsplit(url).path.lower().startswith("/jobs")
                    else "startup_directory"
                )
            return source_type

    return "other_web_source"


def _company_name_key(value):
    """Normalize a company name for comparison."""
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _company_name_domain_key(value):
    """Normalize a company name for conservative domain matching."""
    name = str(value).strip().lower()

    # Remove a website extension when it is included in the company name.
    name = re.sub(
        r"\.(" + "|".join(sorted(NAME_EXTENSIONS, key=len, reverse=True)) + r")$",
        "",
        name,
    )

    # Remove common legal suffixes.
    words = re.findall(r"[a-z0-9]+", name)

    while words and words[-1] in NAME_SUFFIXES:
        words.pop()

    return _company_name_key("".join(words))


def _domain_company_key(url):
    """Get the main domain label for company identity comparison."""
    host = _host(url)

    if not host:
        return ""

    labels = host.split(".")

    # Ignore common subdomains such as careers.company.com.
    if labels and labels[0] in NON_COMPANY_SUBDOMAINS:
        labels = labels[1:]

    if not labels:
        return ""

    return _company_name_key(labels[0])


def _domain_matches_company(company_name, url):
    """
    Require the main domain label to match the normalized company name.

    This intentionally favours avoiding false-positive domains over
    automatically accepting every possible branding variation.
    """
    name_key = _company_name_domain_key(company_name)
    domain_key = _domain_company_key(url)

    return bool(name_key and domain_key and name_key == domain_key)


def save_search_cache(path, results, searches, num_results, tbs=None):
    """Persist compact SerpApi results before calling Gemini."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    cache = {
        "cache_version": CACHE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "num_results_per_query": num_results,
        "tbs": tbs,
        "searches": searches,
        "search_result_count": len(results),
        "search_results": results,
    }

    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(cache, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)

    LOG.info("Saved %d search results to cache: %s", len(results), path)
    return path


def load_search_cache(path):
    """Load and validate previously saved compact SerpApi results."""
    path = Path(path)

    if not path.exists():
        raise FileNotFoundError(
            f"Search cache not found: {path}. Run without --reuse-cache first."
        )

    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"Could not read search cache {path}: {exc}") from exc

    if not isinstance(cache, dict):
        raise ValueError("Search cache must contain a JSON object")

    if cache.get("cache_version") != CACHE_VERSION:
        raise ValueError(
            "Search cache version is incompatible. Run a fresh search to rebuild it."
        )

    results = cache.get("search_results")
    searches = cache.get("searches")

    if not isinstance(results, list) or not isinstance(searches, list):
        raise ValueError("Search cache is missing search_results or searches arrays")

    required_fields = {
        "search_name",
        "query_signal_type",
        "title",
        "url",
        "snippet",
        "date",
    }

    for index, item in enumerate(results):
        if not isinstance(item, dict):
            raise ValueError(f"Invalid cached result at position {index}")

        if not required_fields.issubset(item):
            raise ValueError(f"Cached result {index} is missing required fields")

        if not _is_http_url(str(item.get("url") or "")):
            raise ValueError(f"Cached result {index} has an invalid URL")

    LOG.info("Loaded %d search results from cache: %s", len(results), path)
    return cache


def build_extraction_prompt(results):
    """Give Gemini search evidence without unnecessary restrictions."""
    evidence = json.dumps(results, ensure_ascii=False)

    return f"""
Identify potential European B2B SaaS companies in these search results.

Extract a company whenever its identity and a relevant signal are
reasonably supported by the result.

Do not require every field to be known.
Use empty strings for missing information.
Do not invent information.
Do not identify the hiring platform as the employer.

The search query's signal type is a hint, not proof.
Use the actual title and snippet to identify the signal.

Return candidates with:
- company_name
- company_website
- domain
- careers_url
- hiring_source_type
- hiring_evidence
- country
- company_type
- signal_type
- potential_fit
- evidence_signal
- evidence_summary
- source_urls
- evidence_date
- confidence
- reasoning

Use only exact URLs from the supplied evidence.
If the company is identifiable but its website is unknown,
keep the candidate for manual review.

SEARCH RESULTS:
{evidence}
"""


def parse_gemini_response(response_text):
    """Parse Gemini JSON output."""
    cleaned = response_text.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    data = json.loads(cleaned)

    if not isinstance(data, dict):
        raise ValueError("Gemini response must be a JSON object")

    return data


def call_gemini(results, api_key, model=DEFAULT_MODEL, client=None):
    """Extract company candidates from search results."""
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set")

    if not results:
        return {"leads": []}

    gemini = client or genai.Client(api_key=api_key)

    for attempt in range(MAX_ATTEMPTS):
        try:
            response = gemini.models.generate_content(
                model=model,
                contents=build_extraction_prompt(results),
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=LEAD_SCHEMA,
                    temperature=0.2,
                    max_output_tokens=6000,
                ),
            )

            if not response.text:
                raise RuntimeError("Gemini returned an empty response")

            data = parse_gemini_response(response.text)

            if not isinstance(data.get("leads"), list):
                raise ValueError("Gemini response has no leads array")

            return data

        except Exception as exc:
            if attempt == MAX_ATTEMPTS - 1:
                raise RuntimeError(f"Gemini failed: {exc}") from exc

            LOG.warning("Gemini attempt %d failed: %s", attempt + 1, exc)
            time.sleep(2 ** attempt)

    raise RuntimeError("Gemini failed after retries")


def _clean(value, limit=1200):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _clean_date(value):
    if not isinstance(value, str):
        return None

    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def _validate_candidates(raw_leads, search_results):
    """Separate verified leads, unresolved candidates and rejected records."""
    allowed_urls = {
        _canonical_url(item["url"])
        for item in search_results
        if item.get("url")
    }

    accepted = {}
    unresolved = []
    rejected = []

    for number, item in enumerate(raw_leads[:20], start=1):
        if not isinstance(item, dict):
            rejected.append({
                "candidate_number": number,
                "reason": "Candidate is not an object",
            })
            continue

        name = _clean(item.get("company_name"), 200)

        if not name:
            rejected.append({
                "candidate_number": number,
                "reason": "Missing company name",
            })
            continue

        candidate_sources = item.get("source_urls")
        if not isinstance(candidate_sources, list):
            candidate_sources = []

        sources = []
        for url in candidate_sources:
            if isinstance(url, str) and _canonical_url(url) in allowed_urls:
                if url not in sources:
                    sources.append(url)

        if not sources:
            rejected.append({
                "candidate_number": number,
                "company_name": name,
                "reason": "No source URL matches the search results",
            })
            continue

        signal = str(item.get("signal_type") or "").lower().strip()
        fit = str(item.get("potential_fit") or "uncertain").lower().strip()

        if signal not in SIGNAL_TYPES:
            rejected.append({
                "candidate_number": number,
                "company_name": name,
                "reason": "Invalid signal type",
            })
            continue

        if fit not in FITS:
            fit = "uncertain"

        summary = _clean(item.get("evidence_summary"))
        evidence = _clean(item.get("evidence_signal"))

        if not summary:
            rejected.append({
                "candidate_number": number,
                "company_name": name,
                "reason": "Missing evidence summary",
            })
            continue

        website = _clean(
            item.get("company_website") or item.get("website"),
            500,
        )

        if _is_platform(website):
            website = ""

        website_domain = normalize_domain(website)
        claimed_domain = normalize_domain(item.get("domain") or "")

        if website_domain and claimed_domain and website_domain != claimed_domain:
            domain = ""
        else:
            domain = website_domain or claimed_domain

        # A domain must both appear in the supplied evidence and match
        # the normalized company name. Similar names are not enough.
        domain_source = next(
            (
                url for url in sources
                if _host(url) == domain
                and _domain_matches_company(name, url)
            ),
            "",
        )

        if not domain_source:
            domain = ""
            website = ""

        official_source = domain_source

        careers_url = _clean(item.get("careers_url"), 1000)
        if _canonical_url(careers_url) not in allowed_urls:
            careers_url = ""

        source_type = next(
            (
                _source_type(url)
                for url in sources
                if _source_type(url) != "other_web_source"
            ),
            "other_web_source",
        )

        if not careers_url and signal == "hiring":
            careers_url = next(
                (
                    url for url in sources
                    if _source_type(url) in {
                        "ats",
                        "startup_job_board",
                        "professional_network",
                        "remote_job_aggregator",
                        "general_job_board",
                    }
                ),
                "",
            )

        confidence = str(item.get("confidence") or "low").lower()
        if confidence not in CONFIDENCE:
            confidence = "low"

        lead = {
            "company_name": name,
            "company_website": website,
            "website": website,
            "official_website_source_url": official_source,
            "domain": domain,
            "careers_url": careers_url,
            "hiring_source_type": source_type if signal == "hiring" else "",
            "hiring_evidence": (
                _clean(item.get("hiring_evidence") or evidence)
                if signal == "hiring" else ""
            ),
            "country": _clean(item.get("country"), 100),
            "company_type": _clean(item.get("company_type"), 200),
            "signal_type": signal,
            "potential_fit": fit,
            "evidence_signal": evidence,
            "evidence_summary": summary,
            "source_urls": sources,
            "evidence_date": _clean_date(item.get("evidence_date")),
            "confidence": confidence,
            "reasoning": _clean(item.get("reasoning")),
            "verification_needed": not bool(domain),
            "lead_status": "accepted" if domain else "unresolved",
        }

        if not domain:
            lead["unresolved_reason"] = (
                "Corporate domain is missing or does not sufficiently match "
                "the company identity in search evidence"
            )
            unresolved.append(lead)
            continue

        if domain not in accepted:
            accepted[domain] = lead
        else:
            existing = accepted[domain]

            for url in sources:
                if url not in existing["source_urls"]:
                    existing["source_urls"].append(url)

            if evidence and evidence not in existing["evidence_signal"]:
                existing["evidence_signal"] += "; " + evidence

            if summary and summary not in existing["evidence_summary"]:
                existing["evidence_summary"] += "; " + summary

    return list(accepted.values()), unresolved, rejected


def verify_company_domains(candidates, api_key, session=None):
    """Search for and conservatively verify official company websites."""
    verified = []
    unresolved = []

    for candidate in candidates:
        name = candidate["company_name"]
        name_key = _company_name_domain_key(name)

        if not name_key:
            unresolved.append(candidate)
            continue

        query = f'"{name}" official website'

        try:
            payload = search_serpapi(
                query,
                api_key,
                num_results=5,
                session=session,
            )
        except Exception as exc:
            LOG.warning(
                "Website verification failed for %s: %s",
                name,
                exc,
            )
            unresolved.append(candidate)
            continue

        official_match = None

        for result in payload.get("organic_results", []):
            if not isinstance(result, dict):
                continue

            title = str(result.get("title") or "")
            url = str(result.get("link") or "")

            if not _is_http_url(url) or _is_platform(url):
                continue

            # Require the company name to appear in the result title.
            title_key = _company_name_key(title)
            if name_key not in title_key:
                continue

            # Require the actual domain label to match the company name.
            if not _domain_matches_company(name, url):
                continue

            domain = _host(url)
            if not domain:
                continue

            parts = urlsplit(url)
            official_match = {
                "domain": domain,
                "website": f"{parts.scheme}://{parts.netloc}",
                "source_url": url,
            }
            break

        if not official_match:
            candidate["unresolved_reason"] = (
                "Official website could not be confidently matched "
                "to the company name and domain"
            )
            unresolved.append(candidate)
            continue

        candidate["domain"] = official_match["domain"]
        candidate["company_website"] = official_match["website"]
        candidate["website"] = official_match["website"]
        candidate["official_website_source_url"] = official_match["source_url"]
        candidate["verification_needed"] = False
        candidate["lead_status"] = "accepted"
        candidate.pop("unresolved_reason", None)
        verified.append(candidate)

        LOG.info(
            "Verified company domain for %s: %s",
            name,
            official_match["domain"],
        )

    return verified, unresolved


def validate_and_dedupe_leads(raw_leads, search_results):
    """Backward-compatible accepted-leads function."""
    accepted, _, _ = _validate_candidates(raw_leads, search_results)
    return accepted


def write_json_report(
    path,
    leads,
    searches,
    model,
    unresolved_candidates=None,
    rejected_candidates=None,
    candidate_count=None,
):
    """Write the full audit report."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    unresolved = unresolved_candidates or []
    rejected = rejected_candidates or []

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "gemini_model": model,
        "searches": searches,
        "candidate_count": (
            candidate_count if candidate_count is not None
            else len(leads) + len(unresolved) + len(rejected)
        ),
        "lead_count": len(leads),
        "unresolved_count": len(unresolved),
        "rejected_count": len(rejected),
        "leads": leads,
        "unresolved_candidates": unresolved,
        "rejected_candidates": rejected,
    }

    path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def _write_sheet(workbook, title, rows):
    sheet = workbook.create_sheet(title)
    sheet.append([label for label, _ in OUTPUT_COLUMNS])

    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="19324D")

    for lead in rows:
        row = []
        for _, key in OUTPUT_COLUMNS:
            value = lead.get(key, "")
            if key == "source_urls":
                value = "\n".join(value or [])
            row.append(value if value is not None else "")
        sheet.append(row)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    widths = [
        28, 36, 42, 26, 42, 24, 45, 18, 24,
        16, 18, 30, 56, 50, 16, 14, 52, 20, 18,
    ]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def write_xlsx(path, leads, unresolved_candidates=None):
    """Write accepted and unresolved candidates to Excel."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    workbook.remove(workbook.active)

    _write_sheet(workbook, "Accepted leads", leads)
    _write_sheet(workbook, "Unresolved review", unresolved_candidates or [])

    workbook.save(path)
    return path


def run_pipeline(
    *,
    serpapi_key,
    gemini_key,
    search_config,
    output_dir,
    model=DEFAULT_MODEL,
    num_results=5,
    tbs=None,
    session=None,
    gemini_client=None,
    reuse_cache=False,
    cache_file=None,
):
    """Run search, extraction, verification and reporting.

    Normal mode:
      1. Search with SerpApi.
      2. Save compact search evidence to disk.
      3. Extract with Gemini.
      4. Verify unresolved company websites with SerpApi.
      5. Write the normal leads.json and leads.xlsx reports.

    Cache mode:
      1. Load previously saved search evidence.
      2. Extract with Gemini.
      3. Do not call SerpApi.
      4. Write separate cache-replay reports so normal reports
         are not overwritten.
    """
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    cache_path = Path(cache_file) if cache_file else output / "search_cache.json"

    if reuse_cache:
        cache = load_search_cache(cache_path)
        results = cache["search_results"]
        search_reports = cache["searches"]

        LOG.info(
            "Reusing %d cached search results; SerpApi is disabled in this mode",
            len(results),
        )

    else:
        if not serpapi_key:
            raise ValueError("SERPAPI_API_KEY is required for a fresh search")

        searches = load_searches(search_config)
        results = []
        search_reports = []

        for search in searches:
            LOG.info(
                "Searching %s (%s)",
                search["name"],
                search["signal_type"],
            )

            try:
                payload = search_serpapi(
                    search["query"],
                    serpapi_key,
                    num_results=num_results,
                    tbs=tbs,
                    session=session,
                )

                rows = compact_results(
                    payload,
                    search["name"],
                    search["signal_type"],
                    num_results,
                )
                results.extend(rows)

                search_reports.append({
                    **search,
                    "result_count": len(rows),
                    "error": payload.get("error"),
                })

            except Exception as exc:
                LOG.error("Search failed: %s", exc)
                search_reports.append({
                    **search,
                    "result_count": 0,
                    "error": str(exc),
                })

        # Deduplicate by URL before saving and sending evidence to Gemini.
        unique_results = {}
        for item in results:
            url = _canonical_url(item["url"])
            if url:
                unique_results.setdefault(url, item)

        results = list(unique_results.values())

        # Save immediately, before Gemini, so a Gemini failure does not
        # require repeating the SerpApi searches.
        save_search_cache(
            cache_path,
            results,
            search_reports,
            num_results,
            tbs,
        )

    raw_leads = []
    leads = []
    unresolved = []
    rejected = []

    if results:
        LOG.info("%d search results sent to Gemini", len(results))

        response = call_gemini(
            results,
            gemini_key,
            model=model,
            client=gemini_client,
        )

        raw_leads = response["leads"]
        LOG.info("Gemini extracted %d candidates", len(raw_leads))

        leads, unresolved, rejected = _validate_candidates(
            raw_leads,
            results,
        )

        if unresolved and not reuse_cache:
            LOG.info(
                "Verifying official websites for %d candidates",
                len(unresolved),
            )

            newly_verified, unresolved = verify_company_domains(
                unresolved,
                serpapi_key,
                session=session,
            )
            leads.extend(newly_verified)

        elif unresolved and reuse_cache:
            LOG.info(
                "Skipping website verification in cache mode; "
                "%d candidates remain unresolved",
                len(unresolved),
            )

    else:
        LOG.warning("No search results available; skipping Gemini API call")

    # Cache replay has separate filenames. It cannot overwrite the
    # normal reports created by a fresh search and verification run.
    report_prefix = "leads_cache_replay" if reuse_cache else "leads"

    json_path = write_json_report(
        output / f"{report_prefix}.json",
        leads,
        search_reports,
        model,
        unresolved,
        rejected,
        len(raw_leads),
    )

    xlsx_path = write_xlsx(
        output / f"{report_prefix}.xlsx",
        leads,
        unresolved,
    )

    return {
        "search_results": len(results),
        "candidate_count": len(raw_leads),
        "lead_count": len(leads),
        "unresolved_count": len(unresolved),
        "rejected_count": len(rejected),
        "searches": search_reports,
        "json_path": str(json_path),
        "xlsx_path": str(xlsx_path),
        "cache_path": str(cache_path),
        "cache_reused": reuse_cache,
    }


def build_parser():
    parser = argparse.ArgumentParser(
        description="Discover European B2B SaaS prospects."
    )

    parser.add_argument(
        "--search-config",
        default=str(ROOT / "config" / "lead_searches.yaml"),
    )
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "outputs"),
    )
    parser.add_argument(
        "--cache-file",
        default=None,
        help="Path to the SerpApi search cache (default: outputs/search_cache.json).",
    )
    parser.add_argument(
        "--reuse-cache",
        action="store_true",
        help="Reuse saved search results and make no SerpApi requests.",
    )
    parser.add_argument(
        "--results-per-query",
        type=int,
        default=int(os.getenv("SERPAPI_RESULTS_PER_QUERY", "5")),
    )
    parser.add_argument(
        "--model",
        default=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
    )
    parser.add_argument(
        "--tbs",
        default=os.getenv("SERPAPI_TBS", "").strip(),
    )
    parser.add_argument("--verbose", action="store_true")

    return parser


def main(argv=None):
    load_dotenv(ROOT / ".env")
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    serpapi_key = os.getenv("SERPAPI_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

    if not gemini_key:
        print("Missing GEMINI_API_KEY.", file=sys.stderr)
        return 2

    if not args.reuse_cache and not serpapi_key:
        print(
            "Missing SERPAPI_API_KEY. It is required for a fresh search.",
            file=sys.stderr,
        )
        return 2

    try:
        result = run_pipeline(
            serpapi_key=serpapi_key,
            gemini_key=gemini_key,
            search_config=args.search_config,
            output_dir=args.output_dir,
            model=args.model,
            num_results=args.results_per_query,
            tbs=args.tbs or None,
            reuse_cache=args.reuse_cache,
            cache_file=args.cache_file,
        )
    except Exception as exc:
        LOG.exception("Pipeline failed")
        print(f"Run failed: {exc}", file=sys.stderr)
        return 1

    print(f"Search results collected: {result['search_results']}")
    print(f"Gemini candidates: {result['candidate_count']}")
    print(f"Validated leads: {result['lead_count']}")
    print(f"Unresolved candidates: {result['unresolved_count']}")
    print(f"Rejected candidates: {result['rejected_count']}")
    print(f"JSON report: {result['json_path']}")
    print(f"Excel workbook: {result['xlsx_path']}")
    print(f"Search cache: {result['cache_path']}")

    if result["cache_reused"]:
        print("Search mode: reused cache (no SerpApi requests)")
    else:
        print("Search mode: fresh SerpApi searches")

    if result["candidate_count"] == 0:
        print("Gemini found no candidates. Inspect search evidence and prompt.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
