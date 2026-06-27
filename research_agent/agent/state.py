"""Agent state across steps — the memory that makes multi-step reasoning work.

Tracks the ordered step history (the scratchpad), all retrieved sources (deduped by
key), and the set of calls already made (to avoid redundant tool calls).
"""
from __future__ import annotations

import json

from ..tools.base import Source
from .schemas import Step


class AgentState:
    def __init__(self, question: str):
        self.question = question
        self.steps: list[Step] = []
        self.sources: dict[str, Source] = {}   # key -> Source, insertion-ordered
        self._seen: set[str] = set()            # normalized (tool, args) calls

    # --- steps ---
    def add_step(self, step: Step) -> None:
        self.steps.append(step)

    # --- sources ---
    def merge_sources(self, sources: list[Source]) -> None:
        for s in sources:
            if s.key not in self.sources:
                self.sources[s.key] = s

    def source_list(self) -> list[Source]:
        return list(self.sources.values())

    # --- redundant-call detection ---
    @staticmethod
    def _call_key(action: str, action_input: dict) -> str:
        return action + ":" + json.dumps(action_input, sort_keys=True, default=str)

    def is_redundant(self, action: str, action_input: dict) -> bool:
        return self._call_key(action, action_input) in self._seen

    def mark_called(self, action: str, action_input: dict) -> None:
        self._seen.add(self._call_key(action, action_input))

    # --- scratchpad rendered back to the model ---
    def scratchpad(self) -> str:
        if not self.steps:
            return "(no actions taken yet)"
        lines: list[str] = []
        for st in self.steps:
            lines.append(f"Step {st.index + 1}:")
            lines.append(f"  thought: {st.thought}")
            lines.append(f"  action: {st.action}({json.dumps(st.action_input)})")
            lines.append(f"  observation: {st.observation}")
        if self.sources:
            have = ", ".join(s.key for s in self.sources.values())
            lines.append(f"Sources gathered so far ({len(self.sources)}): {have}")
        return "\n".join(lines)
