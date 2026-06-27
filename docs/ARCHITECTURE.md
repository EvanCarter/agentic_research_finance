# Architecture

> **Status: design-stage.** Describes the intended structure of the agent. No code is
> written yet. Decisions and their alternatives live in [`DECISIONS.md`](./DECISIONS.md);
> requirement traceability lives in [`REQUIREMENTS.md`](./REQUIREMENTS.md).

---

## 1. One-paragraph summary

A natural-language question goes in; a cited, synthesized answer comes out. A **local
LLM** (via Ollama) drives a **ReAct loop**: it thinks, picks a **tool** from a
**registry** (Wikipedia / arXiv / FRED), reads the **observation**, and repeats —
refining its queries and accumulating **sources** — until it has enough to answer. A
final **synthesis** call turns the collected sources into a direct answer with inline
citations, clearly separating what was *retrieved* from what the model *inferred*. Every
step is written to a **structured trace** (SQLite + JSON) so a reviewer can reconstruct
exactly why each decision was made.

---

## 2. Component map

```
                         ┌──────────────────────────────────────────────┐
   "What is Basel III?"  │                  agent.py (CLI)              │
        ───────────────► │  cli.py: parse args, print answer+sources    │
                         └───────────────┬──────────────────────────────┘
                                         │ question, config
                                         ▼
                         ┌──────────────────────────────────────────────┐
                         │            ReActAgent  (agent/loop.py)        │
                         │   owns the loop + AgentState (agent/state.py) │
                         └───┬───────────────┬───────────────────┬───────┘
                 decide step │     dispatch  │      record       │ synthesize
                             ▼               ▼                   ▼
              ┌───────────────────┐  ┌────────────────┐  ┌──────────────────┐
              │   LLMClient       │  │  ToolRegistry  │  │   Tracer         │
              │  (llm/base.py)    │  │ (tools/registry│  │ (trace/tracer.py)│
              │  OllamaClient     │  │      .py)      │  │  → SQLite + JSON │
              │  schema-constrained│  └───────┬────────┘  └──────────────────┘
              │  JSON output      │          │ name→Tool
              └───────────────────┘          ▼
                                   ┌──────────────────────────────┐
                                   │  Tool (tools/base.py) ABC    │
                                   │  wikipedia.py  arxiv.py      │
                                   │  fred.py (optional)          │
                                   │  run(args) -> ToolResult     │
                                   └──────────────────────────────┘
                                              │ HTTP (httpx)
                                              ▼
                              Wikipedia API · arXiv API · FRED API
```

Final answer assembly is `synthesis.py`, called by the agent once the loop ends.

---

## 3. Planned module layout

```
takehome/
  agent.py                      # CLI shim: python agent.py "question" [flags]
  pyproject.toml                # uv-managed deps
  research_agent/
    cli.py                      # argparse, stdout formatting (answer / --verbose trace)
    config.py                   # env + flags: OLLAMA_MODEL, OLLAMA_HOST, FRED_API_KEY, limits
    llm/
      base.py                   # LLMClient protocol
      ollama_client.py          # default impl: /api/chat, format=<schema>, temp=0, seed
    tools/
      base.py                   # Tool ABC, ToolResult, Source
      registry.py               # ToolRegistry: register/lookup, emit specs to LLM
      wikipedia.py              # key-free
      arxiv.py                  # key-free
      fred.py                   # optional, key-gated
    agent/
      loop.py                   # ReActAgent
      state.py                  # AgentState (steps, sources, dedupe set)
      prompts.py                # system prompt, step schema, synthesis prompt
      schemas.py                # pydantic: Step, Action, ToolResult, Source, FinalAnswer
    synthesis.py                # final-answer + citation formatting/validation
    trace/
      tracer.py                 # per-run trace lifecycle
      store.py                  # SQLite (runs, steps) + JSON export
  examples/                     # saved single-vs-multi runs for README
  tests/                        # mocked-HTTP tool tests + fake-LLM loop tests
  docs/                         # this folder
```

---

## 4. The tool contract (consistent interface)

Every tool is a self-contained module that subclasses one ABC. Nothing else in the
system knows the difference between Wikipedia and FRED — they're all just `Tool`s.

```python
# tools/base.py  (illustrative — not yet implemented)

@dataclass
class Source:
    id: str            # citation key, e.g. "W1", "A2", "F1"
    title: str
    url: str
    snippet: str
    source_type: str   # "wikipedia" | "arxiv" | "fred"

@dataclass
class ToolResult:
    ok: bool
    sources: list[Source]
    summary: str           # short, LLM-facing digest of what was found
    raw: dict              # full payload, persisted to the trace
    error: str | None = None

class Tool(ABC):
    name: str              # registry key + the enum value the LLM selects
    description: str       # LLM-facing: when to use this tool
    args_schema: type[BaseModel]   # validated tool input

    @abstractmethod
    def run(self, args: BaseModel) -> ToolResult: ...
```

**Why this shape**
- `Source` is the single citation primitive — the synthesizer and the trace both consume it.
- `summary` keeps the LLM context small; `raw` keeps the trace complete. The loop shows the
  model the `summary`; the tracer stores the `raw`.
- `args_schema` (pydantic) both validates inputs and is serialized into the LLM's action
  schema, so the model is told exactly what arguments a tool takes.

### Tool registry
`ToolRegistry` holds `name -> Tool`, and exposes:
- `specs()` → the list of `{name, description, args_schema}` injected into the system prompt
  and into the action JSON schema (the `action` enum = registered names).
- `dispatch(name, args)` → validates args against `args_schema`, calls `run`, returns `ToolResult`.

Registration is where **FRED's fail-safe** lives: FRED is added **only if** `FRED_API_KEY`
is set. If absent, the registry logs one warning line and never advertises FRED to the LLM,
so the model cannot select a tool it can't use. `fred.run()` additionally hard-guards on the
missing key as defense-in-depth.

---

## 5. The tools

| Tool | Endpoint(s) | Key? | Returns | Citation form |
|------|-------------|------|---------|---------------|
| `wikipedia_search` | Action API `list=search` + REST `page/summary` | none | top article matches + summary/extract | title + canonical URL |
| `arxiv_search` | `export.arxiv.org/api/query` (Atom) | none | papers: id, title, authors, abstract, date, pdf | arXiv ID + title + URL |
| `fred_search` / `fred_series` | `fred/series/search`, `fred/series/observations` | **free key** | matching series ids; latest observations | series id + title + FRED URL |

All HTTP through `httpx` with per-call timeouts. arXiv Atom parsed with `feedparser`.

---

## 6. The ReAct loop (orchestration)

### Why ReAct
The reference questions vary in how much digging they need ("What is Basel III?" is nearly
one-shot; "regulatory history of Basel III" needs several). ReAct lets the model **decide
adaptively** how many tool calls to make and **refine** queries from what it just saw — and
it emits a natural Thought → Action → Observation trail that *is* the observability trace.
Full rationale and rejected alternatives (plan-and-execute, FSM, frameworks) in
[ADR-003](./DECISIONS.md#adr-003--orchestration-react-loop).

### The reliability lever: schema-constrained decoding
A weak local model will not reliably emit clean tool calls as free text. So each step does
**not** parse `Action:` strings and does **not** rely on native function-calling. Instead it
asks Ollama for output constrained to a JSON schema (`format=<schema>`), enforced at the
sampling layer. Per-step schema (illustrative):

```json
{
  "type": "object",
  "properties": {
    "thought":      { "type": "string" },
    "action":       { "enum": ["wikipedia_search", "arxiv_search", "fred_search", "fred_series", "finish"] },
    "action_input": { "type": "object" }
  },
  "required": ["thought", "action"]
}
```

The `action` enum is built from the registry at runtime, so the model can only pick a tool
that actually exists in this run (e.g. no FRED when the key is absent). This is what makes
the loop survive on a 12B — and it's **model-agnostic**: any Ollama model produces valid
actions, so swapping models is one flag.

### Loop pseudocode
```
state = AgentState(question)
tracer.start_run(question, model)
for step in range(max_steps):
    decision = llm.complete(system_prompt + state.scratchpad(), schema=STEP_SCHEMA)
    tracer.log_step(step, decision.thought, decision.action, decision.action_input)

    if decision.action == "finish":
        break
    if state.is_redundant(decision.action, decision.action_input):
        state.note_redundant(...)            # tell the model; don't re-call the API
        continue

    result = registry.dispatch(decision.action, decision.action_input)   # ToolResult
    tracer.attach_observation(step, result)  # raw_output, sources, latency, error
    state.record(decision, result)           # append step; merge sources; mark (tool,args) seen

answer = synthesize(state)                   # dedicated LLM call over state.sources
tracer.finish_run(answer)
return answer
```

### Guardrails (so failure degrades, never hangs)
- `max_steps` (default ~6) — bounds total tool calls.
- **Redundant-call short-circuit** — `(tool, normalized args)` seen before ⇒ skip the API,
  feed the model a note instead. Satisfies "avoid redundant calls."
- **Per-tool timeout** + overall **wall-clock cap**.
- If the loop hits the cap without `finish`, it still synthesizes from whatever sources it
  has → a partial but honest cited answer.

### State across steps (Tier 2)
`AgentState` is the memory:
- `steps: list[Step]` — the ordered Thought/Action/Observation history (the scratchpad).
- `sources: dict[id, Source]` — everything retrieved so far, deduped by id.
- `seen: set[(tool, args_hash)]` — drives redundant-call detection.

`state.scratchpad()` renders a compact view of prior steps (using each `ToolResult.summary`,
not `raw`) so the model refines instead of repeating, while keeping the context small.

---

## 7. Synthesis & citations

After the loop, `synthesis.py` makes one dedicated LLM call:

- **Input:** the question + the `Source` list (id, title, url, snippet).
- **Instructions:** answer the question directly; support each claim with inline markers
  (`[W1]`, `[A2]`, `[F1]`) that map to the Sources list; put anything the model is inferring
  rather than citing under a clearly labeled **"Agent inference (not directly from
  sources)"** section.
- **Citation validation (post-process):** scan the answer for markers; any marker that
  doesn't map to a retrieved `Source` is dropped/flagged. This prevents the model from
  inventing citations — a real risk with small models.

**stdout shape (default):**
```
<direct answer, with inline [W1]/[A2] markers>

Sources:
  [W1] Basel III — https://en.wikipedia.org/wiki/Basel_III
  [A2] Deep Learning for Credit Risk … (arXiv:2401.01234) — https://arxiv.org/abs/2401.01234

Agent inference (not directly from sources):
  - <clearly labeled model reasoning, if any>
```
`--verbose` additionally prints the ReAct steps (thought / tool / args / observation).

---

## 8. Observability / tracing

Every run is persisted twice: **SQLite** for querying, **JSON** for reading.

### SQLite schema (`traces.db`)
```sql
CREATE TABLE runs (
  run_id      TEXT PRIMARY KEY,   -- uuid
  ts_start    TEXT,
  ts_end      TEXT,
  question    TEXT,
  provider    TEXT,               -- "ollama"
  model       TEXT,               -- e.g. "gemma4:12b"
  num_steps   INTEGER,
  final_answer TEXT,
  llm_ms      INTEGER,            -- total model time (all decisions + synthesis)
  tool_ms     INTEGER,            -- total tool/API time
  total_ms    INTEGER,            -- wall-clock for the whole run
  error       TEXT                -- set if the run crashed mid-flight
);

CREATE TABLE steps (
  run_id      TEXT REFERENCES runs(run_id),
  idx         INTEGER,            -- step index
  ts          TEXT,
  thought     TEXT,              -- the model's reasoning that step
  tool        TEXT,              -- selected tool (or "finish")
  input_args  TEXT,              -- JSON
  observation TEXT,              -- the digest fed back into the next decision
  raw_output  TEXT,              -- JSON, the full ToolResult.raw
  sources     TEXT,              -- JSON list of Source
  llm_ms      INTEGER,           -- time the model took to decide this step
  tool_ms     INTEGER,           -- time the tool/API call took (0 for non-tool steps)
  error       TEXT,
  PRIMARY KEY (run_id, idx)
);
```

This is the literal answer to "log tool selected, input, raw output, reasoning, and final
synthesis" — `thought`/`tool`/`input_args`/`raw_output` per step, `final_answer` per run.

**Timing is split on purpose.** `llm_ms` vs `tool_ms` (per step, and aggregated on the
run) answers the first question every slow run raises — *where did the time go?* On a local
model the answer is almost always the model, not the web API, and the trace proves it:

```sql
-- model time vs API time for a run
SELECT SUM(llm_ms) AS model_ms, SUM(tool_ms) AS api_ms FROM steps WHERE run_id = ?;
```

The same split is surfaced **live** under `--verbose`: the loop prints *before* each
blocking call ("model thinking…", "calling arxiv_search…", "synthesizing…") and again
*after* with elapsed seconds, so the operator sees the wait happening instead of staring
at a frozen terminal. The persisted `llm_ms`/`tool_ms` are the same measurements, kept.

**Crash-resilience.** Steps are written incrementally (one row per decision, as it
happens), and `finish_run` is called from a `finally`-style guard — so if an LLM call dies
mid-loop, the run is still finalized with `error` set and every step taken so far is
already on disk. The trace is most useful exactly when a run fails.

### JSON export
`--trace-json PATH` writes one run as a human-readable JSON document (run metadata + ordered
steps). Good for sharing a single run or eyeballing it without SQL.

### Why SQLite + JSON (not Langfuse/OTel)
Self-contained, zero external services, genuinely queryable (`SELECT … FROM steps WHERE
tool = 'arxiv_search'`), reviewer-friendly. Rationale in
[ADR-004](./DECISIONS.md#adr-004--tracing-sqlite-system-of-record--json-export).

---

## 9. Configuration & reproducibility

| Setting | Source | Default | Purpose |
|---------|--------|---------|---------|
| `OLLAMA_MODEL` | env / `--model` | `gemma4:12b` (dev) | which local model drives the loop |
| `OLLAMA_HOST` | env | `http://localhost:11434` | Ollama endpoint |
| `FRED_API_KEY` | env | _(unset)_ | enables FRED; absent ⇒ fail-safe degradation |
| `max_steps` | `--max-steps` | 6 | loop bound |
| seed / temperature | internal | seed fixed, temp 0 | near-deterministic decisions |

**Reproducibility:** temp 0 + fixed seed makes the LLM's decisions near-deterministic. The
external APIs return live data, so exact text can drift over time — mitigated by committing
**saved example runs** under `examples/` for the README's single-vs-multi comparisons, with
an optional tool record/replay cache as a future enhancement.

---

## 10. Extensibility (what "adding to the foundation" costs)

- **New tool:** add `tools/foo.py` with a `Tool` subclass + register it. The loop, trace, and
  synthesis pick it up unchanged. (e.g. an internal-docs search or SEC EDGAR.)
- **New LLM provider:** implement `LLMClient` (e.g. `groq_client.py`) and select via
  `--provider`. The agent loop is provider-agnostic.
- **New output sink / eval:** the SQLite trace store is the query substrate a future eval
  harness reads from.
