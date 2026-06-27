"""Deterministic orchestration tests — a fake LLM + fake tool, no network or Ollama.

These exercise the ReAct loop's control flow (tool dispatch, redundant-call guard,
premature-finish guard) and the synthesis citation handling in isolation.
"""
import json

from pydantic import BaseModel, Field

from research_agent.agent.loop import ReActAgent
from research_agent.synthesis import synthesize
from research_agent.tools.base import Source, Tool, ToolResult
from research_agent.tools.registry import ToolRegistry
from research_agent.trace.store import TraceStore
from research_agent.trace.tracer import Tracer


class EchoArgs(BaseModel):
    query: str = Field(..., description="query")


class FakeTool(Tool):
    name = "fake_search"
    description = "fake search tool"
    args_schema = EchoArgs

    def __init__(self):
        self.calls = []

    def run(self, args: EchoArgs) -> ToolResult:
        self.calls.append(args.query)
        src = Source(
            key=f"wikipedia:{args.query}",
            title=args.query,
            url="http://example/" + args.query,
            snippet="snippet",
            source_type="wikipedia",
        )
        return ToolResult(ok=True, sources=[src], summary=f"found {args.query}")


class FakeLLM:
    """Returns scripted decisions for complete_json; a fixed answer for complete."""

    def __init__(self, decisions, answer="Final answer [W1].\nAgent inference (not directly from sources):\n- None."):
        self.decisions = list(decisions)
        self.answer = answer

    def complete_json(self, messages, schema):
        return self.decisions.pop(0)

    def complete(self, messages, schema=None):
        return self.answer


def _registry():
    reg = ToolRegistry()
    tool = FakeTool()
    reg.register(tool)
    return reg, tool


def test_loop_runs_tool_then_finishes_and_labels_sources():
    reg, tool = _registry()
    llm = FakeLLM([
        {"thought": "search", "action": "fake_search", "action_input": {"query": "basel"}},
        {"thought": "done", "action": "finish", "action_input": {}},
    ])
    result = ReActAgent(llm, reg, max_steps=5).run("q")
    assert tool.calls == ["basel"]
    assert len(result.sources) == 1
    assert result.sources[0].label == "W1"
    assert "[W1]" in result.answer
    assert "Sources:" in result.answer


def test_redundant_call_is_short_circuited():
    reg, tool = _registry()
    llm = FakeLLM([
        {"thought": "a", "action": "fake_search", "action_input": {"query": "x"}},
        {"thought": "again", "action": "fake_search", "action_input": {"query": "x"}},  # redundant
        {"thought": "done", "action": "finish", "action_input": {}},
    ])
    ReActAgent(llm, reg, max_steps=5).run("q")
    assert tool.calls == ["x"]  # the identical second call never hit the tool


def test_premature_finish_is_guarded():
    reg, tool = _registry()
    llm = FakeLLM([
        {"thought": "bail early", "action": "finish", "action_input": {}},  # guarded at step 0
        {"thought": "ok search", "action": "fake_search", "action_input": {"query": "y"}},
        {"thought": "done", "action": "finish", "action_input": {}},
    ])
    ReActAgent(llm, reg, max_steps=5).run("q")
    assert tool.calls == ["y"]


def test_invalid_citation_markers_removed():
    srcs = [Source(key="wikipedia:A", title="A", url="http://a", snippet="s", source_type="wikipedia")]

    class LLM:
        def complete(self, messages, schema=None):
            return "Answer [W1] plus a hallucinated [W9].\nAgent inference (not directly from sources):\n- None."

    out = synthesize(LLM(), "q", srcs)
    assert "[W1]" in out
    assert "[W9]" not in out
    assert "Sources:" in out
    assert "removed 1 citation marker" in out


def test_unknown_tool_returns_error_not_crash():
    reg, _ = _registry()
    res = reg.dispatch("nonexistent_tool", {"query": "x"})
    assert res.ok is False
    assert "Unknown tool" in res.error


def test_trace_persists_steps_and_run_to_sqlite(tmp_path):
    reg, _ = _registry()
    llm = FakeLLM([
        {"thought": "search basel", "action": "fake_search", "action_input": {"query": "basel"}},
        {"thought": "have enough", "action": "finish", "action_input": {}},
    ])
    store = TraceStore(str(tmp_path / "traces.db"))
    tracer = Tracer(store, "run-1", "q", "fake", "fake-model")

    ReActAgent(llm, reg, max_steps=5, tracer=tracer).run("q")

    # One finalized run row carrying the synthesized final answer.
    run = store._conn.execute("SELECT final_answer, num_steps, ts_end FROM runs WHERE run_id='run-1'").fetchone()
    assert run["ts_end"] is not None          # finalize_run ran
    assert run["final_answer"]                # synthesis captured on the run
    assert run["num_steps"] == 2              # tool call + finish, both recorded

    # The tool step persists raw output, sources, and the model's reasoning.
    steps = {r["tool"]: r for r in store._conn.execute("SELECT * FROM steps WHERE run_id='run-1'")}
    assert set(steps) == {"fake_search", "finish"}     # finish decision is traced, not dropped
    tool_step = steps["fake_search"]
    assert tool_step["thought"] == "search basel"
    assert json.loads(tool_step["input_args"]) == {"query": "basel"}
    assert "wikipedia:basel" in tool_step["sources"]


def test_trace_json_export_round_trips(tmp_path):
    reg, _ = _registry()
    llm = FakeLLM([
        {"thought": "search", "action": "fake_search", "action_input": {"query": "x"}},
        {"thought": "done", "action": "finish", "action_input": {}},
    ])
    store = TraceStore(str(tmp_path / "traces.db"))
    tracer = Tracer(store, "run-2", "q", "fake", "fake-model")
    ReActAgent(llm, reg, max_steps=5, tracer=tracer).run("q")

    out = tmp_path / "run.json"
    store.export_json("run-2", str(out))
    doc = json.loads(out.read_text())
    assert doc["run_id"] == "run-2"
    assert doc["final_answer"]
    assert len(doc["steps"]) == 2
    # JSON columns are re-inflated to nested data, not left as strings.
    assert doc["steps"][0]["input_args"] == {"query": "x"}
