"""Per-run trace lifecycle.

The loop calls `start_run` (implicit at construction) → `log_step` once per ReAct
decision (incrementally, so a partial trace survives a mid-run crash) → `finish_run`.
Tracer keeps running totals so `finish_run` can record aggregate model vs. tool time
without re-reading the DB.
"""
from __future__ import annotations

from datetime import datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Tracer:
    def __init__(self, store, run_id: str, question: str, provider: str, model: str) -> None:
        self.store = store
        self.run_id = run_id
        self._num_steps = 0
        self._llm_ms = 0.0   # accumulated model time (decisions + synthesis)
        self._tool_ms = 0.0  # accumulated tool/API time
        store.insert_run(run_id, _now(), question, provider, model)

    def log_step(
        self,
        idx: int,
        thought: str,
        tool: str,
        input_args: dict,
        observation: str,
        raw_output: dict,
        sources: list[dict],
        llm_ms: float,
        tool_ms: float,
        error: str | None = None,
    ) -> None:
        self._num_steps += 1
        self._llm_ms += llm_ms or 0.0
        self._tool_ms += tool_ms or 0.0
        self.store.insert_step(
            self.run_id, idx, _now(), thought, tool, input_args, observation,
            raw_output, sources, round(llm_ms or 0), round(tool_ms or 0), error,
        )

    def finish_run(self, final_answer: str, synth_ms: float, total_ms: float, error: str | None = None) -> None:
        self._llm_ms += synth_ms or 0.0  # synthesis is another model call
        self.store.finalize_run(
            self.run_id, _now(), self._num_steps, final_answer,
            round(self._llm_ms), round(self._tool_ms), round(total_ms), error,
        )
