"""Discover and qualify public B2B SaaS company signals with SerpApi and Gemini.

The pipeline deliberately does not scrape LinkedIn or sync unverified leads to a CRM.
It sends only compact Google result fields to Gemini, validates returned citations
against the URLs actually returned by SerpApi, deduplicates by domain, and writes
an auditable JSON report plus an XLSX workbook.
"""

from __future__ import annotations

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
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests
import yaml
from dotenv import load_dotenv
from google import genai
from google.genai import types
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from gtm.normalize import normalize_domain

LOG = logging.getLogger("gtm.lead_generation")
ROOT = Path(__file__).resolve().parents[2]
SERPAPI_URL = "https://serpapi.com/search.json"
ALLOWED_SIGNAL_TYPES = {"hiring", "funding", "expansion", "compliance"}
ALLOWED_FITS = {"potential_fit", "uncertain", "not_fit"}
ALLOWED_CONFIDENCE = {"low", "medium", "high"}
DEFAULT_MODEL = "gemini-3.5-flash-lite"
MAX_ATTEMPTS = 3

SYSTEM_INSTRUCTION = """You are a careful B2B sales research analyst. Extract potential European B2B SaaS company leads from the supplied Google search results.

Use only evidence in the supplied result titles, snippets, dates, and URLs. A snippet is preliminary evidence, not independent verification. Do not invent company names, company websites, domains, countries, dates, funding amounts, employee counts, or buyer signals.

A result from a job board, directory, consultant, audit firm, compliance-software vendor, news publisher, or blog is not itself a prospect. A job-board listing may be used only when the employer is explicitly named and the result supports a hiring signal. Exclude compliance vendors and direct competitors. Include a company only if it is identifiable as a European B2B software/SaaS company and its own website/domain is supported by the evidence.

Classify the strongest supported signal as one of: hiring, funding, expansion, compliance. Merge duplicate companies. Cite only the exact original result link(s) provided in the input. Every lead must have at least one citation. If no company meets the requirements, return an empty leads array. Mark every search-derived lead verification_needed=true."""

LEAD_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "leads": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "company_name": {"type": "STRING"},
                    "website": {"type": "STRING"},
                    "domain": {"type": "STRING"},
                    "country": {"type": "STRING"},
                    "company_type": {"type": "STRING"},
                    "signal_type": {
                        "type": "STRING",
                        "enum": sorted(ALLOWED_SIGNAL_TYPES),
                    },
                    "potential_fit": {
                        "type": "STRING",
                        "enum": sorted(ALLOWED_FITS),
                    },
                    "evidence_signal": {"type": "STRING"},
                    "evidence_summary": {"type": "STRING"},
                    "source_urls": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                    },
                    "evidence_date": {"type": "STRING"},
                    "confidence": {
                        "type": "STRING",
                        "enum": sorted(ALLOWED_CONFIDENCE),
                    },
                    "reasoning": {"type": "STRING"},
                    "verification_needed": {"type": "BOOLEAN"},
                },
                "required": [
                    "company_name",
                    "website",
                    "domain",
                    "country",
                    "company_type",
                    "signal_type",
                    "potential_fit",
                    "evidence_signal",
                    "evidence_summary",
                    "source_urls",
                    "evidence_date",
                    "confidence",
                    "reasoning",
                    "verification_needed",
                ],
            },
        }
    },
    "required": ["leads"],
}

OUTPUT_COLUMNS = [
    ("Company name", "company_name"),
    ("Website", "website"),
    ("Domain", "domain"),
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
]


def load_searches(path: str | Path) -> list[dict[str, str]]:
    """Load named, signal-specific Google searches from YAML."""
    with Path(path).open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    searches = data.get("searches")
    if not isinstance(searches, list) or not searches:
        raise ValueError(f"No searches are configured in {path}")

    clean: list[dict[str, str]] = []
    seen_names: set[str] = set()
    for item in searches:
        if not isinstance(item, dict):
            raise ValueError("Each search must be a YAML mapping")
        name = str(item.get("name", "")).strip()
        signal_type = str(item.get("signal_type", "")).strip().lower()
        query = str(item.get("query", "")).strip()
        if not name or not query:
            raise ValueError("Each search needs a name and query")
        if signal_type not in ALLOWED_SIGNAL_TYPES:
            raise ValueError(
                f"Search {name!r} has unsupported signal_type {signal_type!r}"
            )
        if name in seen_names:
            raise ValueError(f"Duplicate search name: {name}")
        seen_names.add(name)
        clean.append({"name": name, "signal_type": signal_type, "query": query})
    return clean


def _retry_after(response: requests.Response | None, attempt: int) -> float:
    if response is not None:
        value = response.headers.get("Retry-After")
        if value:
            try:
                return min(float(value), 60.0)
            except ValueError:
                pass
    return min(2 ** (attempt - 1) + random.random(), 30.0)


def search_serpapi(
    query: str,
    api_key: str,
    *,
    num_results: int = 5,
    tbs: str | None = None,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Run one Google search through SerpApi with bounded retry/backoff."""
    if not api_key:
        raise ValueError("SERPAPI_API_KEY is not set")
    if not 1 <= num_results <= 20:
        raise ValueError("num_results must be between 1 and 20")

    client = session or requests.Session()
    params: dict[str, Any] = {
        "engine": "google",
        "q": query,
        "api_key": api_key,
        "num": num_results,
        "google_domain": "google.com",
        "filter": "true",
    }
    # Optional. Leave unset by default: qdr:m previously produced no results.
    if tbs and tbs.strip():
        params["tbs"] = tbs.strip()

    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response: requests.Response | None = None
        try:
            response = client.get(SERPAPI_URL, params=params, timeout=(10, 45))
            if response.status_code == 429 or response.status_code >= 500:
                raise _RetryableSearchError(
                    f"SerpApi HTTP {response.status_code}", response=response
                )
            if response.status_code >= 400:
                raise RuntimeError(
                    f"SerpApi HTTP {response.status_code}: {response.text[:500]}"
                )
            payload = response.json()
            if not isinstance(payload, dict):
                raise RuntimeError("SerpApi returned a non-object JSON response")
            return payload
        except _RetryableSearchError as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS:
                break
            delay = _retry_after(exc.response, attempt)
            LOG.warning("SerpApi temporary error; retry %d/%d in %.1fs", attempt, MAX_ATTEMPTS - 1, delay)
            time.sleep(delay)
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS:
                break
            delay = _retry_after(response, attempt)
            LOG.warning("SerpApi network error; retry %d/%d in %.1fs", attempt, MAX_ATTEMPTS - 1, delay)
            time.sleep(delay)
    raise RuntimeError(f"SerpApi request failed after {MAX_ATTEMPTS} attempts: {last_error}")


class _RetryableSearchError(Exception):
    def __init__(self, message: str, response: requests.Response | None = None):
        super().__init__(message)
        self.response = response


def compact_results(
    payload: dict[str, Any],
    *,
    search_name: str,
    signal_type: str,
    max_results: int,
) -> list[dict[str, str]]:
    """Keep only concise evidence fields; discard bulky SerpApi metadata."""
    rows = payload.get("organic_results") or []
    if not isinstance(rows, list):
        return []
    compact: list[dict[str, str]] = []
    for row in rows[:max_results]:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        link = str(row.get("link") or "").strip()
        snippet = str(row.get("snippet") or "").strip()
        if not title or not snippet or not _is_http_url(link):
            continue
        compact.append({
            "search_name": search_name,
            "query_signal_type": signal_type,
            "title": title[:300],
            "url": link,
            "snippet": snippet[:700],
            "date": str(row.get("date") or "")[:80],
        })
    return compact


def _is_http_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
        return parts.scheme in {"http", "https"} and bool(parts.netloc)
    except ValueError:
        return False


def _canonical_url(value: str) -> str:
    """Normalize harmless URL differences for citation membership checking."""
    try:
        parts = urlsplit(value.strip())
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return ""
        host = parts.netloc.lower()
        path = parts.path.rstrip("/") or "/"
        return urlunsplit((parts.scheme.lower(), host, path, parts.query, ""))
    except ValueError:
        return ""


def build_extraction_prompt(results: list[dict[str, str]]) -> str:
    evidence = json.dumps(results, ensure_ascii=False, separators=(",", ":"))
    return (
        "Extract up to 10 qualifying European B2B SaaS companies from these "
        "Google search results. For every lead, cite one or more exact URLs from "
        "the input. Do not cite a job board, article publisher, consultant, or "
        "compliance vendor as the prospect. If no named employer or company meets "
        "the rules, return {\"leads\":[]} . Keep source_urls as an array of "
        "strings and evidence_date as an empty string if no explicit date is shown.\n\n"
        "Search result evidence:\n" + evidence
    )


def call_gemini(
    results: list[dict[str, str]],
    api_key: str,
    *,
    model: str = DEFAULT_MODEL,
    client: Any | None = None,
) -> dict[str, Any]:
    """Request schema-constrained JSON from Gemini."""
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set")
    if not results:
        return {"leads": []}
    gemini = client or genai.Client(api_key=api_key)
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = gemini.models.generate_content(
                model=model,
                contents=build_extraction_prompt(results),
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=LEAD_SCHEMA,
                    temperature=0.1,
                    max_output_tokens=5000,
                ),
            )
            text = getattr(response, "text", None)
            if not text:
                raise RuntimeError("Gemini returned no text (possibly blocked or empty)")
            parsed = parse_gemini_response(text)
            if not isinstance(parsed.get("leads"), list):
                raise ValueError("Gemini JSON must contain a leads array")
            return parsed
        except Exception as exc:  # SDK exception types differ across SDK versions.
            last_error = exc
            code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            transient = code in {408, 429, 500, 502, 503, 504} or isinstance(
                exc, (TimeoutError, ConnectionError)
            )
            # Do not repeat authorization, invalid-request, or schema errors.
            if code is not None and not transient:
                raise RuntimeError(f"Gemini request failed (HTTP/status {code}): {exc}") from exc
            if attempt == MAX_ATTEMPTS or (code is None and attempt == 2):
                break
            delay = min(2 ** (attempt - 1) + random.random(), 20.0)
            LOG.warning("Gemini temporary/ambiguous error; retry %d/%d in %.1fs", attempt, MAX_ATTEMPTS - 1, delay)
            time.sleep(delay)
    raise RuntimeError(f"Gemini request failed after retries: {last_error}") from last_error


def parse_gemini_response(text: str) -> dict[str, Any]:
    """Parse JSON, tolerating an accidental Markdown code fence."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Gemini response must be a JSON object")
    return data


def _clean_text(value: Any, *, limit: int = 1200) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _clean_evidence_date(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        # Do not translate relative dates into invented calendar dates.
        return None


def validate_and_dedupe_leads(
    raw_leads: list[Any],
    search_results: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Validate model fields, enforce evidence URL provenance, and dedupe domains."""
    allowed_urls = {
        _canonical_url(item.get("url", ""))
        for item in search_results
        if item.get("url")
    }
    deduped: dict[str, dict[str, Any]] = {}
    confidence_rank = {"low": 0, "medium": 1, "high": 2}

    for index, item in enumerate(raw_leads[:10], start=1):
        if not isinstance(item, dict):
            LOG.warning("Skipping lead %d: not an object", index)
            continue
        company_name = _clean_text(item.get("company_name"), limit=200)
        website = _clean_text(item.get("website"), limit=500)
        domain = normalize_domain(website)
        claimed_domain = normalize_domain(item.get("domain") or "")
        if not company_name or not website or not domain:
            LOG.warning("Skipping lead %d: missing company name, website, or domain", index)
            continue
        if claimed_domain and claimed_domain != domain:
            LOG.warning("Skipping %s: supplied domain does not match its website", company_name)
            continue

        sources = item.get("source_urls")
        if not isinstance(sources, list):
            LOG.warning("Skipping %s: source_urls is not an array", company_name)
            continue
        verified_sources: list[str] = []
        for source in sources:
            if isinstance(source, str) and _canonical_url(source) in allowed_urls:
                if source not in verified_sources:
                    verified_sources.append(source)
        if not verified_sources:
            LOG.warning("Skipping %s: no source URL matches the SerpApi evidence", company_name)
            continue

        signal_type = str(item.get("signal_type") or "").strip().lower()
        fit = str(item.get("potential_fit") or "").strip().lower()
        confidence = str(item.get("confidence") or "low").strip().lower()
        if signal_type not in ALLOWED_SIGNAL_TYPES or fit not in ALLOWED_FITS:
            LOG.warning("Skipping %s: invalid signal_type or potential_fit", company_name)
            continue
        if confidence not in ALLOWED_CONFIDENCE:
            confidence = "low"

        evidence_signal = _clean_text(item.get("evidence_signal"), limit=500)
        evidence_summary = _clean_text(item.get("evidence_summary"), limit=1200)
        if not evidence_signal or not evidence_summary:
            LOG.warning("Skipping %s: missing evidence text", company_name)
            continue

        lead = {
            "company_name": company_name,
            "website": website,
            "domain": domain,
            "country": _clean_text(item.get("country"), limit=100),
            "company_type": _clean_text(item.get("company_type"), limit=200),
            "signal_type": signal_type,
            "potential_fit": fit,
            "evidence_signal": evidence_signal,
            "evidence_summary": evidence_summary,
            "source_urls": verified_sources,
            "evidence_date": _clean_evidence_date(item.get("evidence_date")),
            "confidence": confidence,
            "reasoning": _clean_text(item.get("reasoning"), limit=1200),
            "verification_needed": True,
        }

        existing = deduped.get(domain)
        if existing is None:
            deduped[domain] = lead
            continue

        for url in lead["source_urls"]:
            if url not in existing["source_urls"]:
                existing["source_urls"].append(url)
        for field in ("evidence_signal", "evidence_summary", "reasoning"):
            old = existing.get(field, "")
            new = lead.get(field, "")
            if new and new not in old:
                existing[field] = f"{old}; {new}" if old else new
        if confidence_rank[confidence] > confidence_rank[existing["confidence"]]:
            existing["confidence"] = confidence
            existing["signal_type"] = signal_type
            existing["potential_fit"] = fit
        if not existing.get("evidence_date") and lead.get("evidence_date"):
            existing["evidence_date"] = lead["evidence_date"]

    return list(deduped.values())


def write_json_report(
    path: str | Path,
    *,
    leads: list[dict[str, Any]],
    searches: list[dict[str, Any]],
    model: str,
) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "gemini_model": model,
        "searches": searches,
        "lead_count": len(leads),
        "leads": leads,
    }
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dest


def write_xlsx(path: str | Path, leads: list[dict[str, Any]]) -> Path:
    """Write leads to a formatted workbook; URL arrays become newline-separated text."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "New leads"
    headers = [label for label, _ in OUTPUT_COLUMNS]
    sheet.append(headers)
    header_fill = PatternFill("solid", fgColor="19324D")
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"

    for lead in leads:
        row = []
        for _, key in OUTPUT_COLUMNS:
            value = lead.get(key)
            if key == "source_urls":
                value = "\n".join(value or [])
            elif key == "verification_needed":
                value = bool(value)
            row.append(value if value is not None else "")
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{sheet.max_row}"

    widths = {
        "A": 28, "B": 36, "C": 26, "D": 18, "E": 24, "F": 16,
        "G": 18, "H": 30, "I": 56, "J": 50, "K": 16, "L": 14,
        "M": 52, "N": 20,
    }
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width
    sheet.row_dimensions[1].height = 32
    workbook.save(dest)
    return dest


def run_pipeline(
    *,
    serpapi_key: str,
    gemini_key: str,
    search_config: str | Path,
    output_dir: str | Path,
    model: str = DEFAULT_MODEL,
    num_results: int = 5,
    tbs: str | None = None,
    session: requests.Session | None = None,
    gemini_client: Any | None = None,
) -> dict[str, Any]:
    """Execute search -> extract -> validate/dedupe -> JSON/XLSX."""
    searches = load_searches(search_config)
    compact: list[dict[str, str]] = []
    search_reports: list[dict[str, Any]] = []

    for search in searches:
        LOG.info("Searching %s (%s)", search["name"], search["signal_type"])
        try:
            payload = search_serpapi(
                search["query"],
                serpapi_key,
                num_results=num_results,
                tbs=tbs,
                session=session,
            )
            error = payload.get("error")
            rows = compact_results(
                payload,
                search_name=search["name"],
                signal_type=search["signal_type"],
                max_results=num_results,
            )
            if error:
                LOG.warning("SerpApi search %s returned an error: %s", search["name"], error)
            elif not rows:
                LOG.warning("SerpApi search %s returned no usable organic results", search["name"])
            compact.extend(rows)
            search_reports.append({
                **search,
                "result_count": len(rows),
                "error": str(error) if error else None,
            })
        except Exception as exc:
            LOG.error("Search %s failed: %s", search["name"], exc)
            search_reports.append({**search, "result_count": 0, "error": str(exc)})

    # Deduplicate the compact evidence set by URL before sending to Gemini.
    evidence_by_url: dict[str, dict[str, str]] = {}
    for item in compact:
        evidence_by_url.setdefault(_canonical_url(item["url"]), item)
    compact = list(evidence_by_url.values())

    if compact:
        response_data = call_gemini(
            compact,
            gemini_key,
            model=model,
            client=gemini_client,
        )
        leads = validate_and_dedupe_leads(response_data.get("leads", []), compact)
    else:
        LOG.warning("No search results available; skipping Gemini to avoid an empty API call")
        leads = []

    out = Path(output_dir)
    json_path = write_json_report(
        out / "leads.json", leads=leads, searches=search_reports, model=model
    )
    xlsx_path = write_xlsx(out / "leads.xlsx", leads)
    return {
        "search_results": len(compact),
        "lead_count": len(leads),
        "searches": search_reports,
        "json_path": str(json_path),
        "xlsx_path": str(xlsx_path),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find evidence-backed European B2B SaaS leads with SerpApi and Gemini."
    )
    parser.add_argument(
        "--search-config",
        default=str(ROOT / "config" / "lead_searches.yaml"),
        help="YAML file containing one Google query per signal (default: config/lead_searches.yaml)",
    )
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "outputs"),
        help="Directory for leads.json and leads.xlsx (default: outputs/)",
    )
    parser.add_argument(
        "--results-per-query",
        type=int,
        default=int(os.getenv("SERPAPI_RESULTS_PER_QUERY", "5")),
        help="Organic results requested per query (1-20; default: 5)",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
        help=f"Gemini model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--tbs",
        default=os.getenv("SERPAPI_TBS", "").strip(),
        help="Optional Google time filter such as qdr:m. Blank by default because it may return no results.",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Show debug-level logs"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    serpapi_key = os.getenv("SERPAPI_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not serpapi_key or not gemini_key:
        print(
            "Missing API key. Copy .env.example to .env and set SERPAPI_API_KEY and GEMINI_API_KEY.",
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
        )
    except Exception as exc:
        LOG.exception("Lead-generation run failed")
        print(f"Run failed: {exc}", file=sys.stderr)
        return 1

    print(f"Search results collected: {result['search_results']}")
    print(f"Validated leads: {result['lead_count']}")
    print(f"JSON report: {result['json_path']}")
    print(f"Excel workbook: {result['xlsx_path']}")
    if result["lead_count"] == 0:
        print("No qualifying leads were found. Review leads.json for per-query diagnostics.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())