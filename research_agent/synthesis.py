"""Final-answer synthesis + citation handling.

Assigns stable citation labels (W1, A2, F1) to retrieved sources, prompts the LLM to
write a direct, inline-cited answer that separates retrieved facts from its own
inference, validates the citations it used, and appends an authoritative Sources list
built from the *actual* retrieved sources (so citations are always verifiable).
"""
from __future__ import annotations

import re
import textwrap

from .tools.base import Source

_LABEL_PREFIX = {"wikipedia": "W", "arxiv": "A", "fred": "F", "edgar": "E"}
_MARKER_RE = re.compile(r"\[([A-Z]\d+)\]")


def assign_labels(sources: list[Source]) -> list[Source]:
    counters: dict[str, int] = {}
    for s in sources:
        prefix = _LABEL_PREFIX.get(s.source_type, "S")
        counters[prefix] = counters.get(prefix, 0) + 1
        s.label = f"{prefix}{counters[prefix]}"
    return sources


def format_source_line(s: Source) -> str:
    if s.source_type == "arxiv":
        arxiv_id = s.key.split(":", 1)[1]
        return f"  [{s.label}] {s.title} (arXiv:{arxiv_id}) — {s.url}"
    return f"  [{s.label}] {s.title} — {s.url}"


def build_synthesis_prompt(question: str, sources: list[Source]) -> str:
    if sources:
        blocks = [
            f"[{s.label}] ({s.source_type}) {s.title}\nURL: {s.url}\nContent: {s.snippet}"
            for s in sources
        ]
        sources_text = "\n\n".join(blocks)
    else:
        sources_text = "(no sources were retrieved)"

    return f"""You are writing the final answer to a research question for a finance team.

Question: {question}

Sources (each tagged with a citation label):

{sources_text}

Write a clear, direct answer. Requirements:
- Lead with a direct answer to the question.
- Support factual claims with inline citations in square brackets using the labels above, \
e.g. [W1] or [A2]. Only use labels that appear above; never invent labels or sources.
- If the sources are insufficient to fully answer, say so plainly.
- End with a section titled exactly:
  Agent inference (not directly from sources):
  Under it, briefly list any conclusions, connections, or context you added that are NOT \
directly stated in the sources. If you added none, write "- None.".

Do NOT write your own "Sources:" list — it is appended automatically. Plain text/markdown."""


def _fallback_answer(question: str, sources: list[Source], error: Exception) -> str:
    """If the LLM synthesis call fails outright, still hand back the gathered sources
    rather than losing the whole run."""
    lines = [
        f"_(Automated synthesis was unavailable — {type(error).__name__}: {error}. "
        f"Returning the sources retrieved for this question.)_",
        "",
        f"Findings for: {question}",
        "",
    ]
    for s in sources:
        lines.append(f"- [{s.label}] {s.title}: {textwrap.shorten(s.snippet, 200)}")
    lines += ["", "Agent inference (not directly from sources):", "- None (synthesis step did not run)."]
    return "\n".join(lines)


def synthesize(llm, question: str, sources: list[Source]) -> str:
    sources = assign_labels(sources)
    valid_labels = {s.label for s in sources}
    prompt = build_synthesis_prompt(question, sources)

    try:
        answer = llm.complete([{"role": "user", "content": prompt}]).strip()
        # Citation validation: strip any marker that doesn't map to a real source.
        used = set(_MARKER_RE.findall(answer))
        invalid = used - valid_labels
        if invalid:
            for label in invalid:
                answer = answer.replace(f"[{label}]", "")
            answer += f"\n\n_(note: removed {len(invalid)} citation marker(s) with no matching source)_"
    except Exception as e:  # noqa: BLE001 — resilience boundary: never lose the run
        answer = _fallback_answer(question, sources, e)

    # Authoritative Sources list, built from what was actually retrieved.
    if sources:
        answer += "\n\nSources:\n" + "\n".join(format_source_line(s) for s in sources)
    else:
        answer += "\n\nSources: (none retrieved)"
    return answer
