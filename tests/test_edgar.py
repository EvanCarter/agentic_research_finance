"""EDGAR tool parsing tests — no network. `httpx.get` is monkeypatched to return
canned SEC payloads so we exercise response parsing, URL construction, citation
sources, and CIK resolution deterministically.
"""
from research_agent.tools import edgar
from research_agent.tools.edgar import (
    EdgarCompanyFilingsArgs,
    EdgarCompanyFilingsTool,
    EdgarFullTextSearchArgs,
    EdgarFullTextSearchTool,
)


class FakeResponse:
    def __init__(self, json_data, status_code=200):
        self._json = json_data
        self.status_code = status_code

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_full_text_search_parses_hits_and_builds_doc_url(monkeypatch):
    payload = {
        "hits": {
            "hits": [
                {
                    "_id": "0000320193-23-000106:aapl-20230930.htm",
                    "_source": {
                        "ciks": ["0000320193"],
                        "display_names": ["Apple Inc. (AAPL) (CIK 0000320193)"],
                        "file_type": "10-K",
                        "file_date": "2023-11-03",
                        "period_ending": "2023-09-30",
                    },
                }
            ]
        }
    }
    captured = {}

    def fake_get(url, params=None, **kwargs):
        captured["url"] = url
        captured["params"] = params
        return FakeResponse(payload)

    monkeypatch.setattr(edgar.httpx, "get", fake_get)

    tool = EdgarFullTextSearchTool()
    result = tool.run(EdgarFullTextSearchArgs(query="climate risk", forms="10-K", limit=5))

    assert result.ok
    assert captured["params"] == {"q": "climate risk", "forms": "10-K"}
    assert len(result.sources) == 1
    src = result.sources[0]
    assert src.source_type == "edgar"
    assert src.title == "Apple Inc. (AAPL) — 10-K (filed 2023-11-03)"
    # CIK leading zeros stripped; accession dashes removed; filename appended.
    assert src.url == "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm"
    assert src.key == "edgar:0000320193-23-000106:aapl-20230930.htm"


def test_full_text_search_empty_is_ok_not_error(monkeypatch):
    monkeypatch.setattr(edgar.httpx, "get", lambda *a, **k: FakeResponse({"hits": {"hits": []}}))
    result = EdgarFullTextSearchTool().run(EdgarFullTextSearchArgs(query="nonexistent zzz"))
    assert result.ok
    assert result.sources == []


def test_company_filings_resolves_ticker_and_filters_form(monkeypatch):
    tickers = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
    submissions = {
        "name": "Apple Inc.",
        "filings": {
            "recent": {
                "accessionNumber": ["0000320193-23-000106", "0000320193-23-000077"],
                "form": ["10-K", "8-K"],
                "filingDate": ["2023-11-03", "2023-08-04"],
                "primaryDocument": ["aapl-20230930.htm", "ex.htm"],
                "reportDate": ["2023-09-30", "2023-08-03"],
            }
        },
    }

    def fake_get(url, params=None, **kwargs):
        if "company_tickers" in url:
            return FakeResponse(tickers)
        if "submissions" in url:
            return FakeResponse(submissions)
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(edgar.httpx, "get", fake_get)

    tool = EdgarCompanyFilingsTool()
    result = tool.run(EdgarCompanyFilingsArgs(company="aapl", form="10-K", limit=5))

    assert result.ok
    assert len(result.sources) == 1  # only the 10-K, the 8-K is filtered out
    src = result.sources[0]
    assert src.title == "Apple Inc. — 10-K (filed 2023-11-03)"
    assert src.url == "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm"


def test_company_filings_resolves_full_name_with_punctuation(monkeypatch):
    """The official full name 'JPMorgan Chase & Co.' (trailing period, '&') must resolve
    to the SEC title 'JPMORGAN CHASE & CO' — the bug found during verification."""
    tickers = {"0": {"cik_str": 19617, "ticker": "JPM", "title": "JPMORGAN CHASE & CO"}}
    submissions = {
        "name": "JPMORGAN CHASE & CO",
        "filings": {"recent": {
            "accessionNumber": ["0000019617-26-000001"],
            "form": ["10-K"], "filingDate": ["2026-02-13"],
            "primaryDocument": ["jpm.htm"], "reportDate": ["2025-12-31"],
        }},
    }

    def fake_get(url, params=None, **kwargs):
        return FakeResponse(tickers if "company_tickers" in url else submissions)

    monkeypatch.setattr(edgar.httpx, "get", fake_get)
    result = EdgarCompanyFilingsTool().run(EdgarCompanyFilingsArgs(company="JPMorgan Chase & Co."))
    assert result.ok
    assert result.sources[0].title.startswith("JPMORGAN CHASE & CO")


def test_company_filings_unknown_company_returns_error(monkeypatch):
    monkeypatch.setattr(
        edgar.httpx, "get",
        lambda *a, **k: FakeResponse({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}),
    )
    result = EdgarCompanyFilingsTool().run(EdgarCompanyFilingsArgs(company="NoSuchCo"))
    assert result.ok is False
    assert "No SEC filer matched" in result.error
