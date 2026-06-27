"""FRED tool — Federal Reserve Economic Data. Requires a free API key.

Two tools:
  - fred_search: find series IDs by keyword (GDP, unemployment, fed funds rate, ...)
  - fred_series: fetch the latest observations (the actual numbers) for a series ID

Fail-safe: these tools are only registered when FRED_API_KEY is set (see cli.py), so the
LLM never sees them otherwise. As defense-in-depth, run() also hard-guards on a missing
key. Citations are the series ID + title + FRED series URL.
"""
from __future__ import annotations

import httpx
from pydantic import BaseModel, Field

from .base import Source, Tool, ToolResult

FRED_BASE = "https://api.stlouisfed.org/fred"


class FredSearchArgs(BaseModel):
    query: str = Field(..., description="Keyword(s) for an economic data series, e.g. 'unemployment rate'")
    limit: int = Field(5, description="Number of series to return, 1-10")


class FredSearchTool(Tool):
    name = "fred_search"
    description = (
        "Search FRED (Federal Reserve Economic Data) for economic data SERIES IDs by "
        "keyword (GDP, interest rates, unemployment, inflation, etc.). Returns series IDs "
        "and titles. Follow up with fred_series to get the actual numbers."
    )
    args_schema = FredSearchArgs

    def __init__(self, api_key: str | None, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout

    def run(self, args: FredSearchArgs) -> ToolResult:
        if not self.api_key:
            return ToolResult(ok=False, error="FRED_API_KEY not configured; FRED is unavailable.")
        limit = max(1, min(args.limit, 10))
        resp = httpx.get(
            f"{FRED_BASE}/series/search",
            params={
                "search_text": args.query,
                "api_key": self.api_key,
                "file_type": "json",
                "limit": limit,
                "order_by": "popularity",
                "sort_order": "desc",
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        series = data.get("seriess", [])

        sources: list[Source] = []
        digest: list[str] = []
        for s in series:
            sid = s["id"]
            title = s.get("title", sid)
            units = s.get("units", "")
            freq = s.get("frequency", "")
            notes = (s.get("notes") or "")[:200]
            sources.append(
                Source(
                    key=f"fred:{sid}",
                    title=f"{title} ({sid})",
                    url=f"https://fred.stlouisfed.org/series/{sid}",
                    snippet=f"{units}; {freq}. {notes}",
                    source_type="fred",
                )
            )
            digest.append(f"- {sid}: {title} [{units}, {freq}]")

        if not sources:
            return ToolResult(ok=True, summary=f"No FRED series found for '{args.query}'.", raw={"query": args.query})
        return ToolResult(
            ok=True,
            sources=sources,
            summary="FRED series found (use fred_series with an ID for data):\n" + "\n".join(digest),
            raw={"query": args.query, "count": len(sources)},
        )


class FredSeriesArgs(BaseModel):
    series_id: str = Field(..., description="A FRED series ID, e.g. 'UNRATE', 'GDP', 'FEDFUNDS'")
    limit: int = Field(12, description="Number of most-recent observations to return")


class FredSeriesTool(Tool):
    name = "fred_series"
    description = (
        "Fetch the most recent observations (dated values) for a FRED series ID. Use after "
        "fred_search to get the actual economic numbers behind a series."
    )
    args_schema = FredSeriesArgs

    def __init__(self, api_key: str | None, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout

    def run(self, args: FredSeriesArgs) -> ToolResult:
        if not self.api_key:
            return ToolResult(ok=False, error="FRED_API_KEY not configured; FRED is unavailable.")
        sid = args.series_id.strip().upper()
        limit = max(1, min(args.limit, 50))

        with httpx.Client(timeout=self.timeout) as client:
            meta_resp = client.get(
                f"{FRED_BASE}/series",
                params={"series_id": sid, "api_key": self.api_key, "file_type": "json"},
            )
            if meta_resp.status_code != 200:
                return ToolResult(ok=False, error=f"FRED series '{sid}' not found ({meta_resp.status_code}).")
            meta = meta_resp.json().get("seriess", [{}])[0]
            title = meta.get("title", sid)
            units = meta.get("units", "")

            obs_resp = client.get(
                f"{FRED_BASE}/series/observations",
                params={
                    "series_id": sid,
                    "api_key": self.api_key,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": limit,
                },
            )
            obs_resp.raise_for_status()
            observations = obs_resp.json().get("observations", [])

        points = [f"{o['date']}: {o['value']}" for o in observations if o.get("value") not in (None, ".")]
        snippet = f"{title} ({units}). Recent: " + "; ".join(points[:limit])
        source = Source(
            key=f"fred:{sid}",
            title=f"{title} ({sid})",
            url=f"https://fred.stlouisfed.org/series/{sid}",
            snippet=snippet[:600],
            source_type="fred",
        )
        return ToolResult(
            ok=True,
            sources=[source],
            summary=f"FRED {sid} — {title} ({units}):\n" + "\n".join(points[:limit]),
            raw={"series_id": sid, "observations": observations[:limit]},
        )
