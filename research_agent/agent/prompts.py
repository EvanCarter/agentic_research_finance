"""Prompt construction for the ReAct loop."""
from __future__ import annotations


def build_system_prompt(specs: list[dict]) -> str:
    tool_docs: list[str] = []
    for s in specs:
        arg_parts = []
        for name, meta in s["args"].items():
            req = "" if meta["required"] else ", optional"
            arg_parts.append(f"{name} ({meta['type']}{req}): {meta['description']}")
        args_block = "; ".join(arg_parts) if arg_parts else "(none)"
        tool_docs.append(f"- {s['name']}: {s['description']}\n    args: {args_block}")
    tools_block = "\n".join(tool_docs)

    return f"""You are a research assistant for a banking/finance team. You answer questions \
by searching external sources, then citing them.

You work step by step. At EACH step you respond with a SINGLE JSON object and nothing \
else:
  {{"thought": "<your reasoning>", "action": "<tool name or 'finish'>", "action_input": {{<args>}}}}

Available tools:
{tools_block}

How to work:
- Gather evidence with tools before answering. Use specific, targeted queries.
- After each observation, decide if you have enough. If not, call another tool — you may \
refine the query or switch tools based on what you learned.
- Do NOT repeat an identical tool call. If results are thin, change the query or tool.
- For economic numbers (rates, GDP, unemployment), use fred_search to find a series ID, \
then fred_series to get the values (when available).
- For a specific U.S. public company's disclosures or filings (10-K, 10-Q, 8-K), use \
edgar_company_filings (by ticker/name); for a topic or phrase across many companies' \
filings, use edgar_full_text_search. Prefer Wikipedia for general background about a \
company or a filing type itself.
- When you have enough to answer well, respond with action "finish" and action_input {{}}. \
A separate step writes the final cited answer, so you do not write prose here.
"""


def build_user_prompt(question: str, scratchpad: str) -> str:
    return f"""Research question: {question}

Work so far:
{scratchpad}

Respond with your next single JSON action."""
