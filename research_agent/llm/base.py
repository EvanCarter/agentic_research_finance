"""The LLM client interface.

Any provider (Ollama today; Groq/Gemini later) implements this. The agent loop only
depends on these two methods, so swapping providers never touches orchestration.
"""
from __future__ import annotations

from typing import Protocol


class LLMClient(Protocol):
    def complete(self, messages: list[dict], schema: dict | None = None) -> str:
        """Return the model's text response. If `schema` (a JSON Schema) is given, the
        response is constrained to match it (structured output)."""
        ...

    def complete_json(self, messages: list[dict], schema: dict) -> dict:
        """Like `complete`, but parse the schema-constrained response into a dict."""
        ...
