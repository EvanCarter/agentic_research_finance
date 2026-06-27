"""SEC EDGAR tool — U.S. public-company filings. No API key required.

EDGAR is key-free; the SEC only asks for a descriptive User-Agent with a contact
(see https://www.sec.gov/os/accessing-edgar-data). Two tools, mirroring FRED's
search-then-drill shape:
  - edgar_full_text_search: find filings mentioning a word/phrase across all companies
  - edgar_company_filings:  list one company's recent filings (resolved by ticker/name)

Citations are the accession number + company/form/date + a direct link to the filing
document on sec.gov, so a reviewer can open the primary source.
"""
from __future__ import annotations

import re

import httpx
from pydantic import BaseModel, Field

from .base import Source, Tool, ToolResult


def _norm(s: str) -> str:
    """Lowercase and strip punctuation (periods, '&', commas) so that 'JPMorgan
    Chase & Co.' and the SEC's 'JPMORGAN CHASE & CO' compare equal."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s.lower())).strip()

EFTS_SEARCH = "https://efts.sec.gov/LATEST/search-index"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
# SEC requires a descriptive User-Agent identifying the caller + contact.
USER_AGENT = "research-agent/0.1 (takehome; contact: evancarter21@gmail.com)"


def _doc_url(cik, accession: str, filename: str) -> str:
    """Build a direct link to a filing document (or its folder if no primary doc)."""
    cik_int = int(str(cik).lstrip("0") or "0")
    acc_nodash = accession.replace("-", "")
    base = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}"
    return f"{base}/{filename}" if filename else f"{base}/"


class EdgarFullTextSearchArgs(BaseModel):
    query: str = Field(..., description="Word or exact phrase to search for across filings, e.g. 'climate risk'")
    forms: str = Field("", description="Optional comma-separated form types to filter, e.g. '10-K' or '10-K,10-Q'")
    limit: int = Field(5, description="Number of matching filings to return, 1-10")


class EdgarFullTextSearchTool(Tool):
    name = "edgar_full_text_search"
    description = (
        "Full-text search across SEC EDGAR filings (10-K, 10-Q, 8-K, proxies, etc.) for a "
        "word or phrase. Returns the matching filings — company, form type, date, and a "
        "direct link. Best for 'which companies disclosed X' or 'filings mentioning <topic>' "
        "questions about U.S. public companies. Covers filings from 2001 onward."
    )
    args_schema = EdgarFullTextSearchArgs

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    def run(self, args: EdgarFullTextSearchArgs) -> ToolResult:
        limit = max(1, min(args.limit, 10))
        params = {"q": args.query}
        if args.forms.strip():
            params["forms"] = args.forms.strip()

        resp = httpx.get(
            EFTS_SEARCH,
            params=params,
            timeout=self.timeout,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits", {}).get("hits", [])[:limit]

        sources: list[Source] = []
        digest: list[str] = []
        for hit in hits:
            src = hit.get("_source", {})
            accession, _, filename = hit.get("_id", "").partition(":")
            ciks = src.get("ciks", []) or [""]
            display = (src.get("display_names") or ["Unknown filer"])[0]
            company = " ".join(display.split("(CIK", 1)[0].split())
            form = src.get("file_type") or src.get("root_form") or "filing"
            date = src.get("file_date", "")
            period = src.get("period_ending", "")
            url = _doc_url(ciks[0], accession, filename)
            snippet = f"{company}: {form} filed {date}" + (f" (period ending {period})" if period else "")
            sources.append(
                Source(
                    key=f"edgar:{accession}:{filename}",
                    title=f"{company} — {form} (filed {date})",
                    url=url,
                    snippet=snippet[:600],
                    source_type="edgar",
                )
            )
            digest.append(f"- {company}: {form} ({date}) — accession {accession}")

        if not sources:
            return ToolResult(ok=True, summary=f"No EDGAR filings found for '{args.query}'.", raw={"query": args.query})
        return ToolResult(
            ok=True,
            sources=sources,
            summary="EDGAR filings matching the query:\n" + "\n".join(digest),
            raw={"query": args.query, "forms": args.forms, "count": len(sources)},
        )


class EdgarCompanyFilingsArgs(BaseModel):
    company: str = Field(..., description="Company ticker or name, e.g. 'JPM' or 'JPMorgan'")
    form: str = Field("", description="Optional form type to filter, e.g. '10-K', '10-Q', '8-K'")
    limit: int = Field(5, description="Number of most-recent filings to return, 1-10")


class EdgarCompanyFilingsTool(Tool):
    name = "edgar_company_filings"
    description = (
        "Look up a specific U.S. public company's recent SEC filings by ticker or name "
        "(e.g. 'JPM', 'JPMorgan'). Optionally filter by form type (10-K, 10-Q, 8-K). "
        "Returns the company's filings with dates and direct links. Best for 'what is "
        "<company>'s latest 10-K' or 'recent 8-Ks from <company>' questions."
    )
    args_schema = EdgarCompanyFilingsArgs

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self._ticker_map: dict | None = None  # cached ticker/name -> CIK index

    def run(self, args: EdgarCompanyFilingsArgs) -> ToolResult:
        headers = {"User-Agent": USER_AGENT}
        cik, resolved_name = self._resolve_cik(args.company, headers)
        if cik is None:
            return ToolResult(ok=False, error=f"No SEC filer matched '{args.company}'.")

        resp = httpx.get(
            SUBMISSIONS.format(cik=cik),
            timeout=self.timeout,
            headers=headers,
            follow_redirects=True,
        )
        if resp.status_code != 200:
            return ToolResult(ok=False, error=f"EDGAR submissions for CIK {cik} not found ({resp.status_code}).")
        data = resp.json()
        name = data.get("name", resolved_name)
        recent = data.get("filings", {}).get("recent", {})
        accessions = recent.get("accessionNumber", [])
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        primary_docs = recent.get("primaryDocument", [])
        report_dates = recent.get("reportDate", [])

        form_filter = args.form.strip().upper()
        limit = max(1, min(args.limit, 10))
        sources: list[Source] = []
        digest: list[str] = []
        for i, accession in enumerate(accessions):
            form = forms[i] if i < len(forms) else ""
            if form_filter and not form.upper().startswith(form_filter):
                continue
            date = dates[i] if i < len(dates) else ""
            doc = primary_docs[i] if i < len(primary_docs) else ""
            report = report_dates[i] if i < len(report_dates) else ""
            url = _doc_url(cik, accession, doc)
            snippet = f"{name}: {form} filed {date}" + (f" (period {report})" if report else "")
            sources.append(
                Source(
                    key=f"edgar:{accession}",
                    title=f"{name} — {form} (filed {date})",
                    url=url,
                    snippet=snippet[:600],
                    source_type="edgar",
                )
            )
            digest.append(f"- {form} filed {date} (accession {accession})")
            if len(sources) >= limit:
                break

        if not sources:
            scope = f" of type {form_filter}" if form_filter else ""
            return ToolResult(ok=True, summary=f"No filings{scope} found for {name}.", raw={"cik": cik})
        return ToolResult(
            ok=True,
            sources=sources,
            summary=f"Recent SEC filings for {name} (CIK {cik}):\n" + "\n".join(digest),
            raw={"cik": cik, "company": name, "count": len(sources)},
        )

    def _resolve_cik(self, company: str, headers: dict) -> tuple[int | None, str]:
        """Resolve a ticker or name to a (CIK, official name).

        Priority: exact ticker > exact normalized name > normalized substring >
        token-subset (all query words appear in the title). Normalizing both sides
        means punctuation/word-order differences ('JPMorgan Chase & Co.' vs the SEC's
        'JPMORGAN CHASE & CO') no longer break the match.
        """
        if self._ticker_map is None:
            resp = httpx.get(TICKERS, timeout=self.timeout, headers=headers, follow_redirects=True)
            resp.raise_for_status()
            self._ticker_map = resp.json()

        needle = company.strip()
        upper = needle.upper()
        nq = _norm(needle)
        nq_tokens = set(nq.split())

        exact_name: tuple[int, str] | None = None
        substr: tuple[int, str] | None = None
        token: tuple[int, str] | None = None
        for entry in self._ticker_map.values():
            ticker = str(entry.get("ticker", "")).upper()
            title = str(entry.get("title", ""))
            cik = int(entry.get("cik_str", 0))
            if ticker == upper:
                return cik, title  # ticker is unambiguous — return immediately
            nt = _norm(title)
            if exact_name is None and nt == nq:
                exact_name = (cik, title)
            elif substr is None and nq and nq in nt:
                substr = (cik, title)
            elif token is None and nq_tokens and nq_tokens <= set(nt.split()):
                token = (cik, title)
        match = exact_name or substr or token
        return match if match else (None, needle)
