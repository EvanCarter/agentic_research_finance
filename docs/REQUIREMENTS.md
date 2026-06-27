# Requirements & Traceability Matrix

> **Status: design-stage.** This document restates every requirement from the takehome
> prompt and maps it to the design element that will satisfy it. No code exists yet —
> the "Where it lives" column points at the planned module from
> [`ARCHITECTURE.md`](./ARCHITECTURE.md). This is the checklist a reviewer (and the
> implementer) can grade against.

Legend: ✅ designed & locked · 🔜 designed, not yet built · ⭐ stretch / nice-to-have

---

## Tier 1 — Working Agent (Required)

### 1.1 Reviewer can clone, install, and run from the README without reading code
| # | Requirement | How the design satisfies it | Where it lives | State |
|---|-------------|------------------------------|----------------|-------|
| 1.1.1 | Clone → install deps → run by following README only | `uv`-managed project; README has a copy-paste quickstart (install Ollama, pull model, `uv sync`, `uv run agent.py "…"`) | `README.md`, `pyproject.toml` | 🔜 |
| 1.1.2 | No paid API keys; reviewer spends no money | LLM runs **locally via Ollama** (zero cost, no key). The two key-free tools (Wikipedia, arXiv) carry the agent; FRED is optional | `research_agent/llm/ollama_client.py`, `docs/DECISIONS.md#adr-001` | ✅ |

### 1.2 Tool integration & agent orchestration
| # | Requirement | How the design satisfies it | Where it lives | State |
|---|-------------|------------------------------|----------------|-------|
| 1.2.1 | Integrate **≥ 2** of Wikipedia / arXiv / FRED | All **three** integrated: Wikipedia + arXiv (key-free) + FRED (optional) | `research_agent/tools/{wikipedia,arxiv,fred}.py` | 🔜 |
| 1.2.2 | Each tool is a **self-contained module** with a **consistent interface** | Every tool subclasses one `Tool` ABC: `name`, `description`, `args_schema`, `run(args) -> ToolResult`. One file per tool, no cross-tool imports | `research_agent/tools/base.py` | ✅ |
| 1.2.3 | Agent receives NL question and **decides which tool(s)** to call | ReAct loop: the LLM emits a schema-constrained action each step choosing a tool from the registry enum | `research_agent/agent/loop.py` | ✅ |
| 1.2.4 | Use an **LLM to drive planning and synthesis** | LLM drives every step decision **and** the final synthesis call | `research_agent/agent/loop.py`, `research_agent/synthesis.py` | ✅ |
| 1.2.5 | Locally-runnable model **or** free cloud tier; **no paid keys**; documented choice + tradeoffs | Local Ollama chosen; tradeoffs vs Groq/Gemini/HF in ADR-001 | `docs/DECISIONS.md#adr-001`, `README.md` | ✅ |
| 1.2.6 | Document the **orchestration pattern** (ReAct / plan-execute / FSM) and **why** | ReAct chosen; rationale + rejected alternatives in ADR-003 | `docs/DECISIONS.md#adr-003`, `README.md` | ✅ |

### 1.3 Answer synthesis
| # | Requirement | How the design satisfies it | Where it lives | State |
|---|-------------|------------------------------|----------------|-------|
| 1.3.1 | Final answer **directly addresses** the question | Synthesis prompt is question-anchored; answer leads with a direct response | `research_agent/synthesis.py`, `research_agent/agent/prompts.py` | ✅ |
| 1.3.2 | **Cites sources** with enough detail to verify (titles, paper IDs, URLs) | `Source = {id, title, url, snippet, source_type}` captured per tool result; inline markers `[W1]/[A2]/[F1]` map to a Sources list with title + id + URL | `research_agent/tools/base.py`, `research_agent/synthesis.py` | ✅ |
| 1.3.3 | **Distinguish retrieved vs inferred** | Synthesis output has a labeled **"Agent inference (not directly from sources)"** section separate from cited claims; citation validator drops markers with no backing `Source` | `research_agent/synthesis.py` | ✅ |
| 1.3.4 | Runnable from CLI, e.g. `python agent.py "What is Basel III?"`, prints answer + citations to stdout | `agent.py` CLI shim; default stdout = answer + Sources | `agent.py`, `research_agent/cli.py` | ✅ |

---

## Tier 2 — Production Thinking (Expected)

### 2.1 Multi-step reasoning
| # | Requirement | How the design satisfies it | Where it lives | State |
|---|-------------|------------------------------|----------------|-------|
| 2.1.1 | Handle questions needing **> 1 round** of tool calls | ReAct loop iterates up to `max_steps`; each step can issue a new tool call informed by prior observations | `research_agent/agent/loop.py` | ✅ |
| 2.1.2 | **Refine search** based on intermediate results (not one-shot) | The scratchpad feeds prior observations back into the next decision; the model narrows/re-queries | `research_agent/agent/{loop,state}.py` | ✅ |
| 2.1.3 | **Maintain state**; know what's retrieved; **avoid redundant calls** | `AgentState` holds ordered steps, accumulated `sources` keyed by id, and a dedupe set of `(tool, args)`; repeat calls are short-circuited | `research_agent/agent/state.py` | ✅ |
| 2.1.4 | Show **≥ 2** reference questions where multi-step beats single-pass; include **both outputs** in README | `--single-pass` flag forces one round; README embeds single vs multi outputs for Basel III + credit-risk-papers questions, saved under `examples/` | `research_agent/cli.py`, `examples/`, `README.md` | 🔜 |

### 2.2 Observability & tracing
| # | Requirement | How the design satisfies it | Where it lives | State |
|---|-------------|------------------------------|----------------|-------|
| 2.2.1 | Every run produces a **structured trace** | Tracer opens a run record at start, appends a row per step, closes with the final synthesis | `research_agent/trace/tracer.py` | ✅ |
| 2.2.2 | Log per step: **tool selected, tool input, raw tool output, agent reasoning, final synthesis** | Step row = `{ts, index, thought, tool, input_args, raw_output, sources, latency, error}`; run row carries the final synthesis | `research_agent/trace/{tracer,store}.py` | ✅ |
| 2.2.3 | Store traces in a **queryable format** (JSON / SQLite / similar) | **SQLite** system of record (`traces.db`: `runs`, `steps`) + **JSON export** via `--trace-json` | `research_agent/trace/store.py` | ✅ |
| 2.2.4 | A reviewer can read a trace and understand **exactly why** each decision was made | Each step persists the model's `thought` alongside the chosen tool, its inputs, and the raw output that drove the next step | `research_agent/trace/store.py` | ✅ |

---

## Cross-cutting / scenario constraints

| # | Constraint (from scenario) | How the design satisfies it | State |
|---|-----------------------------|------------------------------|-------|
| C1 | "No agent infrastructure yet — build the foundation" | Hand-built thin loop + registry; **no LangChain/LangGraph** (ADR-003) | ✅ |
| C2 | "No tool registry" → we provide one | `ToolRegistry` registers tools and emits their specs to the LLM | ✅ |
| C3 | Reviewer can **reproduce results** | temp=0 + fixed seed for near-deterministic decisions; saved example runs in `examples/`; optional record/replay cache ⭐ | ✅ / ⭐ |
| C4 | "without spending money" even if FRED key is absent | FRED **fail-safe degradation**: key absent → warn, skip registration, run on Wiki+arXiv; `run()` hard-guarded against keyless invocation | ✅ |
| C5 | Demonstrate **extensibility** | Adding a tool = drop one `Tool` subclass file + register it; adding an LLM provider = implement `LLMClient`. Documented in ARCHITECTURE | ✅ |

---

## Open items / explicitly deferred
- **Internal-docs tool** — the scenario mentions the research team also searches "internal
  docs," but no such API is in the provided list. Not built; noted as a natural future
  `Tool` to demonstrate the registry's extensibility.
- **Eval harness** — scenario notes none exists; out of scope for Tier 1/2. The trace store
  is the substrate a future eval harness would query.
- **Record/replay tool cache** (C3) — optional; improves fully-offline reproducibility.
