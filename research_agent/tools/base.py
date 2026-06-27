"""The tool contract shared by every tool.

Nothing else in the system knows the difference between Wikipedia and FRED — they are
all just `Tool`s that take validated args and return a `ToolResult` carrying `Source`s.
`Source` is the single citation primitive consumed by both the synthesizer and (later)
the trace.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from pydantic import BaseModel


@dataclass
class Source:
    key: str          # natural unique id for dedup, e.g. "wikipedia:Basel III", "arxiv:2401.01234"
    title: str
    url: str
    snippet: str
    source_type: str  # "wikipedia" | "arxiv" | "fred" | "edgar"
    label: str = ""   # citation label assigned at synthesis time: W1, A2, F1, ...


@dataclass
class ToolResult:
    ok: bool
    sources: list[Source] = field(default_factory=list)
    summary: str = ""              # short, LLM-facing digest of what was found
    raw: dict = field(default_factory=dict)  # full payload (for the trace)
    error: str | None = None


class Tool(ABC):
    #: registry key + the enum value the LLM selects
    name: str
    #: LLM-facing description: when to use this tool
    description: str
    #: pydantic model validating this tool's input
    args_schema: type[BaseModel]

    @abstractmethod
    def run(self, args: BaseModel) -> ToolResult:
        ...

    def validate_args(self, raw_args: dict) -> BaseModel:
        """Coerce/validate raw dict args (from the LLM) into the typed args model."""
        return self.args_schema(**raw_args)
