# Research Agent

A multi-tool research agent for a banking startup: ask a natural-language question, and it
autonomously searches **Wikipedia**, **arXiv**, and **FRED**, then returns a synthesized
answer **with citations** — distinguishing what it *retrieved* from what it *inferred*.

It runs on a **local LLM** (via [Ollama](https://ollama.com)) so a reviewer can reproduce
results **without any API key and without spending money**.

```bash
python agent.py "What is the regulatory history of Basel III?"
```

---

> ## ⚠️ Status: design-stage
> **No code is implemented yet.** This round delivers the design and documentation. Commands,
> file paths, and outputs below describe the **intended** behavior and are the spec the
> implementation will be built (and graded) against. Sections that will be filled in once the
> code runs are marked **_(pending implementation)_**.
>
> Design docs:
> - [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) — every requirement mapped to a design element
> - [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, ReAct loop, tool contract, trace schema
> - [`docs/DECISIONS.md`](docs/DECISIONS.md) — why local LLM, why ReAct, why SQLite, with tradeoffs

---

## What it does

- Takes a research question on the command line.
- An LLM **plans** which tools to call and **refines** its searches across multiple steps
  (it remembers what it already retrieved and avoids redundant calls).
- **Synthesizes** a direct answer with inline citations (`[W1]`, `[A2]`, `[F1]`) mapping to a
  Sources list with titles, paper IDs, and URLs.
- Clearly separates **retrieved facts** from **agent inference**.
- Writes a **structured trace** of every run (SQLite + JSON) so you can see exactly why each
  decision was made.

## Why these choices (short version)

| Choice | What | Why | Tradeoff |
|--------|------|-----|----------|
| **LLM** | Local, via Ollama (default `gemma4:12b`) | $0, no key, offline, on-prem (banking) | Heavier setup; slower; needs a decent local model. Pluggable → Groq/Gemini droppable later |
| **Orchestration** | **ReAct** loop (Thought → Action → Observation) | Adaptive multi-step refinement; the loop *is* the trace | More LLM round-trips; bounded by step caps |
| **Tools** | Wikipedia + arXiv (key-free) + FRED (optional key) | Covers encyclopedic, academic, and economic questions | FRED needs a free key → made optional with fail-safe degradation |
| **Tracing** | SQLite + JSON export | Genuinely queryable, zero external services | No fancy UI |

Full rationale and rejected alternatives: [`docs/DECISIONS.md`](docs/DECISIONS.md).

### Orchestration pattern: ReAct (and how it stays reliable on a local model)
The agent runs a **ReAct** loop: each step the model emits a *thought*, picks a *tool*, reads
the *observation*, and decides what to do next — refining queries until it can answer. To keep
this reliable on a local model, the agent uses **schema-constrained decoding** (Ollama's
`format=<json schema>`) so every step is forced to a valid action whose tool name is restricted
to an enum of registered tools — no fragile text parsing, no dependence on native
function-calling. This also makes the model **swappable by one flag**. See
[`docs/ARCHITECTURE.md` §6](docs/ARCHITECTURE.md#6-the-react-loop-orchestration).

---

## Install & run _(intended — pending implementation)_

### Prerequisites
1. **[uv](https://docs.astral.sh/uv/)** — Python project/dependency manager.
2. **[Ollama](https://ollama.com)** — runs the local model.

### Setup
```bash
# 1. install Ollama (see ollama.com), then pull a model:
ollama pull gemma4:12b          # dev default. Low on RAM? pull a smaller model and pass --model

# 2. install Python deps:
uv sync

# 3. (optional) enable FRED economic data with a free key from
#    https://fred.stlouisfed.org/docs/api/api_key.html :
export FRED_API_KEY=your_free_key      # omit entirely to run on Wikipedia + arXiv only
```

### Run
```bash
uv run agent.py "What is Basel III?"

# pick a different / smaller local model:
uv run agent.py "Summarize recent papers on credit risk modeling" --model llama3.2:3b

# see the agent's reasoning steps:
uv run agent.py "How does the Fed's discount window work?" --verbose

# force a single round (no multi-step refinement) — used for the comparison below:
uv run agent.py "What is the regulatory history of Basel III?" --single-pass
```

### Selected flags
| Flag | Default | Purpose |
|------|---------|---------|
| `--model` | `gemma4:12b` | local Ollama model to use |
| `--max-steps` | `6` | cap on tool-call rounds |
| `--verbose` | off | also print Thought/Action/Observation steps |
| `--single-pass` | off | force one round (single-pass baseline) |
| `--trace-json PATH` | — | export this run's trace as JSON |
| `--no-fred` | off | disable FRED even if a key is set |

> **No FRED key?** The agent still runs — it warns once, skips FRED, and answers from
> Wikipedia + arXiv. The "runs with zero keys" path is always available.

---

## Output shape

```
<direct answer to the question, with inline [W1]/[A2] citation markers>

Sources:
  [W1] Basel III — https://en.wikipedia.org/wiki/Basel_III
  [A2] Deep Learning for Credit Risk … (arXiv:2401.01234) — https://arxiv.org/abs/2401.01234

Agent inference (not directly from sources):
  - <clearly labeled model reasoning, if any>
```

---

## Observability: inspecting a trace _(intended — pending implementation)_

Every run is recorded in `traces.db` (SQLite) and can be exported to JSON.

```bash
# export one run to readable JSON:
uv run agent.py "What is Basel III?" --trace-json run.json

# query across runs — e.g. every arXiv call and how long it took:
sqlite3 traces.db "SELECT run_id, idx, tool, latency_ms FROM steps WHERE tool='arxiv_search';"
```
Each step stores the model's reasoning, the tool it chose, the exact input, and the raw tool
output — so a reviewer can reconstruct *why* each decision was made. Schema in
[`docs/ARCHITECTURE.md` §8](docs/ARCHITECTURE.md#8-observability--tracing).

---

## Multi-step vs single-pass _(pending implementation)_

Tier 2 asks for cases where multi-step beats a single pass. We'll show two, generated with and
without `--single-pass`, outputs saved under `examples/`:

1. **"What is the regulatory history of Basel III?"** — single-pass returns a shallow summary;
   multi-step refines (Basel III → Basel Committee → specific post-2008 reforms) and
   cross-checks across articles.
2. **"Summarize recent papers on credit risk modeling."** — single-pass runs one broad arXiv
   query; multi-step issues refined queries and dedupes papers across rounds.

> _Both full outputs will be pasted here once the agent is implemented._

---

## Limitations & honest caveats

- **Local-model reliability.** Small models reason worse and can wander; bounded by step caps,
  redundant-call detection, and timeouts. A larger `--model` improves quality.
- **Reproducibility is near-, not bit-exact.** Decisions are near-deterministic (temp 0 + fixed
  seed), but live APIs change over time and different models/hardware vary. The committed
  `examples/` runs are the stable reference.
- **Not a search engine.** It synthesizes from a handful of sources per run, not the whole web.
- **No internal-docs tool yet.** The scenario mentions internal docs; that's a natural future
  `Tool` (the registry makes adding one a single file).

## Project layout
See [`docs/ARCHITECTURE.md` §3](docs/ARCHITECTURE.md#3-planned-module-layout) for the full
planned module tree.
