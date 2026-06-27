"""arXiv tool — no API key required.

Queries the arXiv Atom API and parses it with feedparser. Citations are the arXiv ID +
title + abstract-page URL.
"""
from __future__ import annotations

import feedparser
import httpx
from pydantic import BaseModel, Field

from .base import Source, Tool, ToolResult

ARXIV_API = "https://export.arxiv.org/api/query"
USER_AGENT = "research-agent/0.1 (takehome)"


class ArxivArgs(BaseModel):
    query: str = Field(..., description="Search terms for academic papers / preprints")
    max_results: int = Field(5, description="Number of papers to retrieve, 1-10")
    sort_by: str = Field("relevance", description="'relevance' or 'recent' (most recently submitted)")


class ArxivSearchTool(Tool):
    name = "arxiv_search"
    description = (
        "Search arXiv for academic papers and preprints (quantitative finance, machine "
        "learning, statistics, etc.). Returns titles, authors, abstracts, and arXiv IDs. "
        "Best for 'recent papers on X' / 'research on X' questions. Use sort_by='recent' "
        "when recency matters."
    )
    args_schema = ArxivArgs

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    def run(self, args: ArxivArgs) -> ToolResult:
        n = max(1, min(args.max_results, 10))
        params = {"search_query": f"all:{args.query}", "start": 0, "max_results": n}
        if args.sort_by == "recent":
            params["sortBy"] = "submittedDate"
            params["sortOrder"] = "descending"
        else:
            params["sortBy"] = "relevance"

        resp = httpx.get(
            ARXIV_API,
            params=params,
            timeout=self.timeout,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        resp.raise_for_status()
        feed = feedparser.parse(resp.text)

        sources: list[Source] = []
        digest: list[str] = []
        for entry in feed.entries:
            arxiv_id = entry.id.rsplit("/abs/", 1)[-1]
            title = " ".join(entry.title.split())
            abstract = " ".join(entry.summary.split())
            authors = ", ".join(a.get("name", "") for a in getattr(entry, "authors", [])[:4])
            published = getattr(entry, "published", "")[:10]
            sources.append(
                Source(
                    key=f"arxiv:{arxiv_id}",
                    title=title,
                    url=entry.id,
                    snippet=abstract[:600],
                    source_type="arxiv",
                )
            )
            digest.append(f"- {title} (arXiv:{arxiv_id}, {published}) by {authors}: {abstract[:200]}")

        if not sources:
            return ToolResult(ok=True, summary=f"No arXiv papers found for '{args.query}'.", raw={"query": args.query})
        return ToolResult(
            ok=True,
            sources=sources,
            summary="arXiv results:\n" + "\n".join(digest),
            raw={"query": args.query, "count": len(sources), "sort_by": args.sort_by},
        )
