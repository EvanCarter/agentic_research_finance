"""Tool registry: register tools, expose their specs to the LLM, dispatch calls.

This is the "tool registry" the scenario says the company lacks. Registration is also
where FRED's fail-safe lives: the CLI only registers FRED when a key is present, so the
LLM never sees a tool it cannot use.
"""
from __future__ import annotations

from .base import Tool, ToolResult


def _type_name(annotation) -> str:
    return getattr(annotation, "__name__", str(annotation))


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def specs(self) -> list[dict]:
        """Machine-readable tool specs injected into the system prompt."""
        specs: list[dict] = []
        for tool in self._tools.values():
            args: dict[str, dict] = {}
            for fname, finfo in tool.args_schema.model_fields.items():
                args[fname] = {
                    "type": _type_name(finfo.annotation),
                    "required": finfo.is_required(),
                    "description": finfo.description or "",
                    "default": None if finfo.is_required() else finfo.default,
                }
            specs.append({"name": tool.name, "description": tool.description, "args": args})
        return specs

    def dispatch(self, name: str, raw_args: dict) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(ok=False, error=f"Unknown tool: {name!r}. Valid tools: {self.names()}")
        try:
            args = tool.validate_args(raw_args)
        except Exception as e:  # pydantic ValidationError or bad keys
            return ToolResult(ok=False, error=f"Invalid arguments for {name}: {e}")
        try:
            return tool.run(args)
        except Exception as e:  # network, parsing, etc. — never crash the loop
            return ToolResult(ok=False, error=f"{name} failed: {e}")
