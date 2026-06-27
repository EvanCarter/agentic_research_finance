"""Command-line interface.

    uv run agent.py "What is Basel III?"
    uv run agent.py "Summarize recent papers on credit risk modeling" --verbose
    uv run agent.py "How does the Fed's discount window work?" --single-pass
"""
from __future__ import annotations

import argparse
import sys
import uuid

from .agent.loop import ReActAgent
from .config import Config
from .llm.ollama_client import OllamaClient, OllamaError
from .tools.arxiv import ArxivSearchTool
from .tools.edgar import EdgarCompanyFilingsTool, EdgarFullTextSearchTool
from .tools.fred import FredSearchTool, FredSeriesTool
from .tools.registry import ToolRegistry
from .tools.wikipedia import WikipediaSearchTool
from .trace.store import TraceStore
from .trace.tracer import Tracer


def build_registry(cfg: Config) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(WikipediaSearchTool(timeout=cfg.request_timeout))
    reg.register(ArxivSearchTool(timeout=cfg.request_timeout))

    # EDGAR is key-free (SEC only needs a descriptive User-Agent), so it is always on.
    if cfg.use_edgar:
        reg.register(EdgarFullTextSearchTool(timeout=cfg.request_timeout))
        reg.register(EdgarCompanyFilingsTool(timeout=cfg.request_timeout))

    if cfg.use_fred and cfg.fred_api_key:
        reg.register(FredSearchTool(api_key=cfg.fred_api_key, timeout=cfg.request_timeout))
        reg.register(FredSeriesTool(api_key=cfg.fred_api_key, timeout=cfg.request_timeout))
    elif cfg.use_fred and not cfg.fred_api_key:
        print(
            "[warn] FRED_API_KEY not set — running on Wikipedia + arXiv only. "
            "Add a free key to .env to enable FRED.",
            file=sys.stderr,
        )
    return reg


def _parse_args(argv):
    p = argparse.ArgumentParser(
        prog="agent.py",
        description="Multi-tool research agent (Wikipedia + arXiv + SEC EDGAR + FRED) over a local LLM.",
    )
    p.add_argument("question", help="the research question, in quotes")
    p.add_argument("--model", help="Ollama model tag (default from OLLAMA_MODEL or gemma4:26b)")
    p.add_argument("--max-steps", type=int, help="max tool-call rounds (default 6)")
    p.add_argument("--verbose", action="store_true", help="print the agent's reasoning steps to stderr")
    p.add_argument("--single-pass", action="store_true", help="force a single tool round (no refinement)")
    p.add_argument("--no-fred", action="store_true", help="disable FRED even if a key is set")
    p.add_argument("--no-edgar", action="store_true", help="disable the SEC EDGAR tools")
    p.add_argument("--trace-db", default="traces.db", help="SQLite trace DB path (default traces.db)")
    p.add_argument("--trace-json", metavar="PATH", help="also export this run's trace to a JSON file")
    p.add_argument("--no-trace", action="store_true", help="disable trace persistence for this run")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    cfg = Config()
    if args.model:
        cfg.model = args.model
    if args.max_steps:
        cfg.max_steps = args.max_steps
    if args.single_pass:
        cfg.max_steps = 1
    if args.no_fred:
        cfg.use_fred = False
    if args.no_edgar:
        cfg.use_edgar = False
    cfg.verbose = args.verbose

    registry = build_registry(cfg)
    llm = OllamaClient(
        model=cfg.model,
        host=cfg.host,
        temperature=cfg.temperature,
        seed=cfg.seed,
        timeout=cfg.llm_timeout,
    )

    # Tracing is on by default: every run is persisted to SQLite (REQUIREMENTS 2.2.1).
    store = None
    tracer = None
    if not args.no_trace:
        store = TraceStore(args.trace_db)
        tracer = Tracer(store, uuid.uuid4().hex, args.question, "ollama", cfg.model)

    agent = ReActAgent(llm, registry, max_steps=cfg.max_steps, verbose=cfg.verbose, tracer=tracer)

    if cfg.verbose:
        print(
            f"[info] model={cfg.model} tools={registry.names()} max_steps={cfg.max_steps}",
            file=sys.stderr,
        )

    try:
        result = agent.run(args.question)
    except OllamaError as e:
        print(f"\n[error] {e}", file=sys.stderr)
        return 2
    finally:
        if store and tracer:
            if args.trace_json:
                store.export_json(tracer.run_id, args.trace_json)
            print(
                f"[trace] run {tracer.run_id} saved to {args.trace_db}"
                + (f" (json: {args.trace_json})" if args.trace_json else ""),
                file=sys.stderr,
            )
            store.close()

    print("\n" + result.answer)
    return 0
