# Decision Records (ADRs)

> **Status: design-stage.** Each record captures a decision, the alternatives weighed, and
> the tradeoffs accepted. These are the "why" behind [`ARCHITECTURE.md`](./ARCHITECTURE.md).

Format per record: **Context → Options → Decision → Consequences (the tradeoff we accept).**

---

## ADR-001 — LLM backend: local via Ollama

**Context.** The reviewer must run the agent without spending money or using a paid key. We
also like the framing that a *banking* startup keeps research data on-prem. We need an LLM to
drive both planning (tool selection) and synthesis.

**Options.**

| Option | Cost | Setup for reviewer | Reasoning quality | Tool-calling reliability |
|--------|------|--------------------|-------------------|--------------------------|
| **Local — Ollama (chosen)** | $0, offline | Install Ollama + `ollama pull` a model | Good at 12B+, weak at 2–3B | Solved via schema-constrained decoding (ADR-002) |
| Groq free tier | $0 but **needs a free key** + rate limits | Sign up, set key | High (Llama 3.3 70B) | Strong native tool-calling |
| Google Gemini free tier | $0 but **needs a free key** + Google account | Sign up, set key | High | Strong structured output |
| HF Transformers local | $0 | Heavy: Python ML stack, model weights, GPU ideally | Varies | Manual; most plumbing |

**Decision.** **Local via Ollama**, model as a config value (`OLLAMA_MODEL`, dev default
`gemma4:12b`), behind a pluggable `LLMClient` so Groq/Gemini can be added later without
touching the loop.

**Consequences (tradeoffs accepted).**
- ➖ Reviewer must install Ollama and pull a model — heavier first step than pasting a key.
  Mitigated by a precise README quickstart and a small documented fallback model.
- ➖ Local inference is slower (esp. on CPU) and small models reason worse. Mitigated by the
  12B dev default, hard step caps, and schema-constrained decoding.
- ➕ Truly $0, no key, works offline, no rate limits, no data leaves the machine.
- ➕ Pluggable interface keeps the cloud option open as a one-file add.

---

## ADR-002 — Tool-call mechanism: schema-constrained JSON decoding

**Context.** A ReAct loop needs a valid, parseable action from the model **every** step. With
a local ~12B model, this is the single biggest reliability risk.

**Options.**
1. **Free-text ReAct parsing** — model emits `Action: …\nAction Input: …`; we regex-parse.
   Brittle; small models drift from the format and the parse fails mid-loop.
2. **Native function-calling** — rely on the model's trained tool API. Not reliably supported
   across local models (incl. Gemma in Ollama); couples us to model capabilities.
3. **Schema-constrained decoding (chosen)** — Ollama `format=<json schema>` constrains the
   sampler to emit a valid object; the `action` field is an enum of registered tool names.

**Decision.** Option 3.

**Consequences.**
- ➕ **Model-agnostic:** because Ollama enforces the grammar at the sampling layer, the agent
  doesn't depend on whether the model was trained for tools. Any Ollama model yields valid
  actions → "if Gemma underperforms, try another model" is a one-flag change, not a rewrite.
- ➕ The enum is built from the registry at runtime, so the model can't select a tool that
  isn't available this run (e.g. FRED with no key).
- ➖ Slightly more rigid prompting; the model must express intent within the schema. Acceptable.
- ➖ Tied to an Ollama feature; a different provider client must offer equivalent structured
  output (Groq/Gemini both do).

---

## ADR-003 — Orchestration: ReAct loop

**Context.** The prompt explicitly grades "what orchestration pattern and why." Questions range
from near one-shot to genuinely multi-hop.

**Options.**
- **ReAct (chosen)** — interleaved Thought → Action → Observation; the model decides the next
  step from results.
- **Plan-and-execute** — draft the full plan up front, execute, then synthesize.
- **Custom FSM** — hand-coded states/transitions.
- **Framework (LangChain/LangGraph/LlamaIndex)** — adopt an existing agent runtime.

**Decision.** **ReAct**, hand-built.

**Why ReAct over the others.**
- vs **plan-and-execute:** our questions often need *refinement* (a first search reveals the
  right follow-up). A fixed up-front plan can't react to a thin first result; ReAct can. ReAct
  also yields the per-step Thought/Action/Observation trail that *is* the Tier-2 trace, for free.
- vs **FSM:** more code and rigidity for little gain at this scope; ReAct's "next action" is
  itself the state machine, driven by the model.
- vs **framework:** the scenario explicitly says "no orchestration framework — build the
  foundation." A thin, transparent loop is easier for a reviewer to read and grade, avoids
  dependency bloat and version churn, and keeps full control over the trace format. (We could
  port to LangGraph later; the `Tool`/`LLMClient` seams make that cheap.)

**Consequences.**
- ➖ ReAct can wander or loop on a weak model → bounded by `max_steps`, redundant-call
  short-circuit, and timeouts (ARCHITECTURE §6).
- ➖ More LLM round-trips than plan-and-execute (one per step) → slower locally. Acceptable for
  research-quality answers; capped by `max_steps`.
- ➕ Adaptive, naturally observable, minimal dependencies.

---

## ADR-004 — Tracing: SQLite system-of-record + JSON export

**Context.** Tier 2 requires every run to produce a **queryable** structured trace covering
tool, input, raw output, reasoning, and final synthesis.

**Options.**
- **JSONL files only** — simple, human-readable, but querying across runs means grep/scripts.
- **SQLite (chosen) + JSON export** — real queries (`WHERE tool = …`, aggregates) plus a
  readable per-run JSON.
- **Hosted (Langfuse / OpenTelemetry)** — rich UI, but external service + signup/keys.

**Decision.** **SQLite** as the system of record (`runs`, `steps` tables) with a `--trace-json`
export for reading/sharing a single run.

**Consequences.**
- ➕ Genuinely "queryable format" as the requirement asks; zero external dependencies; the
  trace DB is also the substrate a future eval harness would read.
- ➕ JSON export keeps single-run inspection friction-free.
- ➖ Two write paths to keep consistent (mitigated: JSON is derived from the same row data).
- ➖ Not a fancy UI — acceptable; reviewer-readability beats dashboards for a takehome.

---

## ADR-005 — Tools: Wikipedia + arXiv + FRED, with FRED optional

**Context.** Need ≥ 2 of Wikipedia / arXiv / FRED. The scenario's questions span encyclopedic
("regulatory history of Basel III"), academic ("recent papers on credit risk"), and economic
data ("how the discount window works", rates/GDP).

**Decision.** Integrate **all three**. Wikipedia + arXiv are the **key-free core** (guarantee
the zero-cost/zero-key floor). **FRED is optional and key-gated** with fail-safe degradation:
key present → registered; key absent → warn, skip, run on the other two; `run()` hard-guards
against keyless calls.

**Consequences.**
- ➕ Covers all three question archetypes; demonstrates extensibility and graceful degradation.
- ➕ "Runs with zero keys" property always holds via the key-free core.
- ➖ Three tools is more surface to build/test than the minimum two. Bounded by keeping each a
  thin, single-file `Tool`; we deliberately do **not** add a 4th to avoid the
  "rushed-attempt-at-everything" trap the prompt warns about.

---

## ADR-006 — Determinism & reproducibility approach

**Context.** "A reviewer must be able to reproduce your results." LLMs and live web APIs are
both nondeterministic over time.

**Decision.** temperature 0 + fixed seed for the model (near-deterministic decisions); commit
**saved example runs** under `examples/` for the README's single-vs-multi comparisons; treat a
tool **record/replay cache** as an optional future enhancement for fully-offline replay.

**Consequences.**
- ➕ Decision-path is stable run-to-run on the same model; documented examples are stable
  regardless of live-API drift.
- ➖ Exact answer text can still vary if the underlying articles/papers/series change, and across
  different models/hardware. We document this honestly rather than pretend bit-for-bit
  reproducibility. The optional cache would close the gap if needed.
