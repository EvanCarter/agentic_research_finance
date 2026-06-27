"""Typed structures for the agent: a per-step record, the run result, and the JSON
Schema that constrains each ReAct decision."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..tools.base import Source, ToolResult


@dataclass
class Step:
    index: int
    thought: str
    action: str
    action_input: dict
    observation: str = ""
    result: ToolResult | None = None


@dataclass
class AgentResult:
    question: str
    answer: str
    sources: list[Source] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)


def step_schema(tool_names: list[str]) -> dict:
    """JSON Schema for one ReAct decision. `action` is constrained to the registered
    tools plus 'finish', so the model can only pick a tool that exists this run."""
    return {
        "type": "object",
        "properties": {
            "thought": {"type": "string", "description": "brief reasoning about what to do next"},
            "action": {"type": "string", "enum": [*tool_names, "finish"]},
            "action_input": {
                "type": "object",
                "description": "arguments for the chosen tool; {} when action is 'finish'",
            },
        },
        "required": ["thought", "action", "action_input"],
    }
