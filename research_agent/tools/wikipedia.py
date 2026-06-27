"""Wikipedia tool — no API key required.

Uses the Action API to search, then the REST summary endpoint for clean article
extracts. Citations are the article title + canonical URL.
"""
from __future__ import annotations

import re

import httpx
from pydantic import BaseModel, Field

from .base import Source, Tool, ToolResult

WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_REST_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
USER_AGENT = "research-agent/0.1 (takehome; contact: evancarter21@gmail.com)"

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return _TAG_RE.sub("", text or "").replace("&quot;", '"').strip()


class WikipediaArgs(BaseModel):
    query: str = Field(..., description="Search terms for Wikipedia (a topic, person, regulation, or organization)")
    limit: int = Field(3, description="Number of articles to retrieve, 1-5")


class WikipediaSearchTool(Tool):
    name = "wikipedia_search"
    description = (
        "Search Wikipedia for encyclopedic background: definitions, history, regulations, "
        "institutions. Returns article summaries with canonical URLs. Best for 'what is' / "
        "'history of' / 'how does X work' questions."
    )
    args_schema = WikipediaArgs

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    def run(self, args: WikipediaArgs) -> ToolResult:
        limit = max(1, min(args.limit, 5))
        headers = {"User-Agent": USER_AGENT}
        with httpx.Client(timeout=self.timeout, headers=headers, follow_redirects=True) as client:
            search = client.get(
                WIKI_API,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": args.query,
                    "format": "json",
                    "srlimit": limit,
                },
            )
            search.raise_for_status()
            search_json = search.json()
            results = search_json.get("query", {}).get("search", [])

            sources: list[Source] = []
            digest: list[str] = []
            for r in results:
                title = r["title"]
                extract, url = self._fetch_summary(client, title, r.get("snippet", ""))
                sources.append(
                    Source(
                        key=f"wikipedia:{title}",
                        title=title,
                        url=url,
                        snippet=extract[:600],
                        source_type="wikipedia",
                    )
                )
                digest.append(f"- {title}: {extract[:220]}")

        if not sources:
            return ToolResult(ok=True, summary=f"No Wikipedia articles found for '{args.query}'.", raw=search_json)
        return ToolResult(
            ok=True,
            sources=sources,
            summary="Wikipedia results:\n" + "\n".join(digest),
            raw={"query": args.query, "count": len(sources)},
        )

    def _fetch_summary(self, client: httpx.Client, title: str, fallback_snippet: str) -> tuple[str, str]:
        slug = title.replace(" ", "_")
        try:
            resp = client.get(WIKI_REST_SUMMARY.format(title=slug))
            if resp.status_code == 200:
                data = resp.json()
                extract = data.get("extract", "") or _strip_html(fallback_snippet)
                url = (
                    data.get("content_urls", {}).get("desktop", {}).get("page")
                    or f"https://en.wikipedia.org/wiki/{slug}"
                )
                return extract, url
        except Exception:
            pass
        return _strip_html(fallback_snippet), f"https://en.wikipedia.org/wiki/{slug}"
