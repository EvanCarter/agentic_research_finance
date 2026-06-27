"""The ReAct orchestration loop.

Each step: the LLM emits a schema-constrained {thought, action, action_input}; we
dispatch the tool, fold the observation back into state, and repeat — until the model
says 'finish' or we hit max_steps. Then a dedicated synthesis call writes the answer.

Guardrails keep a weak local model from hanging: step cap, redundant-call short-circuit,
and a guard against finishing before any evidence is gathered.

Two cross-cutting concerns are woven in here (Tier 2):
- **Tracing** — an optional `Tracer` is called once per decision, incrementally, so a
  partial trace survives even if a later LLM call crashes mid-run.
- **Live timing** — under `--verbose` we print *before* each blocking call (model /
  tool / synthesis) and again *after* with elapsed seconds, so the operator can see
  where a slow run is actually spending time (almost always: the local model).
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from time import perf_counter

from ..synthesis import synthesize
from ..tools.registry import ToolRegistry
from .prompts import build_system_prompt, build_user_prompt
from .schemas import AgentResult, Step, step_schema
from .state import AgentState

OBS_MAX = 1200  # truncate observations fed back to the model


class ReActAgent:
    def __init__(self, llm, registry: ToolRegistry, max_steps: int = 6, verbose: bool = False, tracer=None):
        self.llm = llm
        self.registry = registry
        self.max_steps = max_steps
        self.verbose = verbose
        self.tracer = tracer

    def run(self, question: str) -> AgentResult:
        state = AgentState(question)
        system = build_system_prompt(self.registry.specs())
        schema = step_schema(self.registry.names())
        run_t0 = perf_counter()

        try:
            self._loop(question, state, system, schema)

            self._live("synthesizing final answer…")
            s0 = perf_counter()
            answer = synthesize(self.llm, question, state.source_list())
            synth_ms = (perf_counter() - s0) * 1000
            self._live(f"synthesis done in {synth_ms / 1000:.1f}s")

            total_ms = (perf_counter() - run_t0) * 1000
            if self.tracer:
                self.tracer.finish_run(answer, synth_ms, total_ms)
            return AgentResult(question=question, answer=answer, sources=state.source_list(), steps=state.steps)
        except Exception as e:  # crash-resilience: still finalize the (partial) trace
            if self.tracer:
                total_ms = (perf_counter() - run_t0) * 1000
                self.tracer.finish_run(f"(run failed: {e})", 0.0, total_ms, error=str(e))
            raise

    def _loop(self, question: str, state: AgentState, system: str, schema: dict) -> None:
        for i in range(self.max_steps):
            user = build_user_prompt(question, state.scratchpad())
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ]

            self._live(f"step {i + 1}: model thinking…")
            t0 = perf_counter()
            decision = self.llm.complete_json(messages, schema)
            llm_ms = (perf_counter() - t0) * 1000

            thought = str(decision.get("thought", "")).strip()
            action = str(decision.get("action", "")).strip()
            action_input = decision.get("action_input") or {}
            if not isinstance(action_input, dict):
                action_input = {}

            self._trace_decision(i, thought, action, action_input, llm_ms)

            if action == "finish":
                if not state.sources and i == 0:
                    # Don't let it bail before gathering anything.
                    obs = "You have not gathered any sources yet. Use a tool first."
                    state.add_step(Step(i, thought, action, action_input, observation=obs))
                    self._trace_obs(obs)
                    self._log(i, thought, action, action_input, obs, {}, [], llm_ms, 0.0, "premature_finish")
                    continue
                # Record the finishing decision (its reasoning) before leaving the loop.
                self._log(i, thought, action, action_input, "(finishing)", {}, [], llm_ms, 0.0, None)
                break

            if state.is_redundant(action, action_input):
                obs = "This exact call was already made. Change the query/tool or finish."
                state.add_step(Step(i, thought, action, action_input, observation=obs))
                self._trace_obs(obs)
                self._log(i, thought, action, action_input, obs, {}, [], llm_ms, 0.0, "redundant")
                continue

            self._live(f"calling {action}({_short_args(action_input)}) …")
            t1 = perf_counter()
            result = self.registry.dispatch(action, action_input)
            tool_ms = (perf_counter() - t1) * 1000
            state.mark_called(action, action_input)

            raw_output: dict = {}
            sources_payload: list[dict] = []
            error = None
            if result.ok:
                state.merge_sources(result.sources)
                obs = result.summary or "(no textual summary)"
                raw_output = result.raw
                sources_payload = [asdict(s) for s in result.sources]
                self._live(f"{action} returned {len(result.sources)} source(s) in {tool_ms / 1000:.2f}s")
            else:
                obs = f"ERROR: {result.error}"
                error = result.error
                self._live(f"{action} failed in {tool_ms / 1000:.2f}s: {result.error}")
            obs = obs[:OBS_MAX]

            state.add_step(Step(i, thought, action, action_input, observation=obs, result=result))
            self._trace_obs(obs)
            self._log(i, thought, action, action_input, obs, raw_output, sources_payload, llm_ms, tool_ms, error)

    # --- tracing hook (persistent, incremental) ---
    def _log(self, idx, thought, action, action_input, observation, raw_output, sources, llm_ms, tool_ms, error):
        if self.tracer:
            self.tracer.log_step(idx, thought, action, action_input, observation, raw_output, sources, llm_ms, tool_ms, error)

    # --- live verbose to stderr (flushed so it shows during, not after, the wait) ---
    def _live(self, msg: str) -> None:
        if self.verbose:
            print(f"   · {msg}", file=sys.stderr, flush=True)

    def _trace_decision(self, i: int, thought: str, action: str, action_input: dict, llm_ms: float) -> None:
        if not self.verbose:
            return
        print(f"\n── Step {i + 1} ──  (model {llm_ms / 1000:.1f}s)", file=sys.stderr)
        print(f"   thought: {thought}", file=sys.stderr)
        print(f"   action:  {action}  args={action_input}", file=sys.stderr, flush=True)

    def _trace_obs(self, obs: str) -> None:
        if not self.verbose:
            return
        shown = obs if len(obs) <= 400 else obs[:400] + " …"
        print(f"   observation: {shown}", file=sys.stderr, flush=True)


def _short_args(args: dict) -> str:
    s = json.dumps(args, default=str)
    return s if len(s) <= 80 else s[:80] + "…"
