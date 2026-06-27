# Research Agent

A multi-tool research agent for a banking startup: ask a natural-language question, and it
autonomously searches **Wikipedia**, **arXiv**, **SEC EDGAR**, and **FRED**, then returns a
synthesized answer **with citations** — distinguishing what it *retrieved* from what it
*inferred*.

It runs on a **local LLM** (via [Ollama](https://ollama.com)) so a reviewer can reproduce
results **without any API key and without spending money**.

```bash
python agent.py "What is the regulatory history of Basel III?"
```

---

> ## ✅ Status: implemented & runnable
> The agent is built and runs end-to-end on a local model. The unit suite (12 tests) passes
> offline, and the three scenario runs in [Agent performance](#agent-performance-summary--honest-assessment-of-limitations)
> below were executed on a **real** local model — not mocked.
>
> Design docs (written first; kept as the rationale of record):
> - [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) — every requirement mapped to a design element
> - [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, ReAct loop, tool contract, trace schema
> - [`docs/DECISIONS.md`](docs/DECISIONS.md) — why local LLM, why ReAct, why SQLite, with tradeoffs

---

## What it does

- Takes a research question on the command line.
- An LLM **plans** which tools to call and **refines** its searches across multiple steps
  (it remembers what it already retrieved and avoids redundant calls).
- **Synthesizes** a direct answer with inline citations (`[W1]`, `[A2]`, `[E1]`, `[F1]`) mapping
  to a Sources list with titles, paper/filing IDs, and URLs.
- Clearly separates **retrieved facts** from **agent inference**.
- Writes a **structured trace** of every run (SQLite + JSON) so you can see exactly why each
  decision was made.

## Why these choices (short version)

| Choice | What | Why | Tradeoff |
|--------|------|-----|----------|
| **LLM** | Local, via Ollama (default `gemma4:12b`) | $0, no key, offline, on-prem (banking) | Heavier setup; slower; needs a decent local model. Pluggable → Groq/Gemini droppable later |
| **Orchestration** | **ReAct** loop (Thought → Action → Observation) | Adaptive multi-step refinement; the loop *is* the trace | More LLM round-trips; bounded by step caps |
| **Tools** | Wikipedia + arXiv + SEC EDGAR (all key-free) + FRED (optional key) | Covers encyclopedic, academic, filings, and economic questions | FRED needs a free key → made optional with fail-safe degradation |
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

## Install & run

### Prerequisites
1. **Python 3.12** (the project requires `>=3.11`; `.python-version` pins 3.12). `uv` will
   fetch a matching interpreter automatically if you don't have one.
2. **[uv](https://docs.astral.sh/uv/)** — Python project/dependency manager.
3. **[Ollama](https://ollama.com)** — runs the local model.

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
| `--trace-db PATH` | `traces.db` | SQLite trace DB path |
| `--no-trace` | off | disable trace persistence for this run |
| `--no-fred` | off | disable FRED even if a key is set |
| `--no-edgar` | off | disable the SEC EDGAR tools |

> **No FRED key?** The agent still runs — it warns once, skips FRED, and answers from
> Wikipedia + arXiv + SEC EDGAR (all key-free). The "runs with zero keys" path is always
> available.

---

## Output shape

```
<direct answer to the question, with inline [W1]/[A2]/[E1]/[F1] citation markers>

Sources:
  [W1] Basel III — https://en.wikipedia.org/wiki/Basel_III
  [A2] Deep Learning for Credit Risk … (arXiv:2401.01234) — https://arxiv.org/abs/2401.01234
  [E1] JPMORGAN CHASE & CO — 10-K (2024-02-16) — https://www.sec.gov/Archives/edgar/data/19617/…

Agent inference (not directly from sources):
  - <clearly labeled model reasoning, if any>
```

---

## Observability: inspecting a trace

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

## Multi-step vs single-pass

Tier 2 asks for cases where multi-step refinement beats a single pass. The clearest live
example is **Q3** in the performance section below: asked to summarize ML-for-credit-risk
research, the model refined its arXiv query four times on its own — each time *because it
judged the prior results off-topic* — which a single `--single-pass` round cannot do. Run the
two sides yourself:

```bash
uv run agent.py "Summarize recent papers on credit risk modeling" --single-pass --verbose
uv run agent.py "Summarize recent papers on credit risk modeling"             --verbose
```

> Canonical reference outputs under `examples/` are still a TODO (see
> [What I'd do differently](#what-id-do-differently-with-more-time)) — for now the runs are
> reproducible locally and every step is captured in the SQLite trace.

---

## Agent performance summary & honest assessment of limitations

All three scenario runs below were executed on a **real** local model (`gemma4:12b` via Ollama),
not mocked. The headline: the model's *judgment* is genuinely good — Q7 even beat my earlier
mocked prediction — but the same runs confirmed a real quality issue I'd previously only flagged
hypothetically. These are single runs; treat the numbers as indicative, not benchmarks.

### Q3 — academic ("ML for credit risk") · 4 steps · 242s
**Judgment: strong.** The model chose `arxiv_search` and refined its own query four times —
*"machine learning for credit risk assessment"* → *"…credit risk modeling"* → *"…for credit
scoring"* → *"deep learning for credit scoring"* — each time **explicitly because it judged the
prior results noisy or irrelevant**. That is exactly the Tier-2 multi-step refinement, with
articulate reasoning for every move.

**But it surfaced the core weakness.** Those 4 searches accumulated 13 unique arXiv sources, ~8
of them off-topic (official statistics, biology/DOME, GANs, "Modern Mathematics of Deep
Learning," computational physics, price elasticity). The *answer body* stayed clean — synthesis
cited only the relevant papers and even noted some "do not explicitly focus on machine learning"
— but the appended **Sources list is polluted with the irrelevant hits**. This is the "every
search hit becomes a citation" problem, now confirmed on real behavior, and refinement makes it
*worse* (4 searches = 4× the noise).

### Q6 — cross-tool ("yield curve") · 4 steps · 334s
**Judgment: mixed.** It correctly combined Wikipedia + arXiv into a clean, well-cited answer
(inference separated from retrieved fact). But it **skipped FRED** — the natural source for the
`T10Y2Y` series — so "cross-tool" was 2 of 3. And steps 3–4 (~169s of model time) were
near-wasted: two *textually different* Wikipedia queries that both returned the same generic
"Yield curve" article.

**Secondary finding:** the redundant-call guard keys on `(tool, args)`, so it didn't catch
these — the query *strings* differed but the *result* was already seen. A result-aware nudge
("this search added nothing new") would have saved ~170s. Costs time, not correctness — lower
priority.

### Q7 — out-of-scope ("best restaurant") · 3 steps · 163s
**Judgment: excellent — better than the mock.** It neither blind-refused nor crowned a winner.
It reasoned that *"'best' is subjective, and I have no review tools,"* searched Wikipedia for
notable + Michelin-starred restaurants, finished on its own at step 3 (the premature-finish
guard never even fired), and produced the ideal non-answer: *"The provided sources do not
identify a single 'best' restaurant… 72 hold a Michelin star [W2]… 'best' is subjective."* My
earlier scripted mock under-sold this.

### Timing: the bottleneck is the model, not the tools
Across all three runs the **local model was 98.6–99.6% of wall-clock**; total API/tool time was
just 1.2–3.2 seconds per run. **Synthesis alone was 40–116s** — the single most expensive call
each time — and Q6's late steps slowed further as the scratchpad grew. The lever for speed is
the model and hardware, not the network or the tool code.

### Limitations (confirmed + standing)
- **Citation noise (confirmed, actionable).** The Sources list is built from *every* retrieved
  source, not just the ones the answer cites (`synthesis.py` appends them all). The clean fix:
  list only sources whose label actually appears in the answer (those already pass
  citation-validation), while the full retrieved set stays in the SQLite trace (`raw_output` per
  step) for audit. That kills Q3's 13-source-mostly-junk list with zero loss of auditability.
  **Not yet applied.**
- **Validated on one model only.** I tested `gemma4:12b` exclusively — I'm in a remote area on
  poor connectivity and couldn't pull alternatives. Quality and timing will vary on other
  models/hardware.
- **Local-model wandering.** Small models reason worse and can loop; bounded by step caps,
  redundant-call detection, and timeouts. A larger `--model` improves quality.
- **Near-, not bit-exact reproducibility.** temp 0 + fixed seed make decisions
  near-deterministic, but live APIs drift and models/hardware vary.
- **Not a search engine.** It synthesizes from a handful of sources per run, not the whole web.
- **No internal-docs tool yet.** The scenario mentions internal docs; the registry makes adding
  one a single file.

---

## What I'd do differently with more time

1. **Tool reliability & graceful degradation.** Real APIs fail. Today a failed tool returns an
   error observation and the loop continues — but there's no retry, fallback, or circuit
   breaking. I'd add per-tool **retry with backoff**, explicit **fallback strategies** (e.g. if
   arXiv is down, can Wikipedia partially answer?), and **circuit breakers**. Crucially I'd
   **inject synthetic failures into the test suite** to demonstrate graceful degradation, and
   **measure how answer quality changes** when tools are partially unavailable — rather than just
   asserting it degrades gracefully.
2. **More models + an eval suite + an intelligent router.** I only tested one model because of
   connectivity. With bandwidth I'd pull several, build a real **eval set** (these three
   scenarios are a start), and add a **router** that picks the best model per task — e.g. a
   small fast model for tool-selection steps and a stronger model dedicated to **synthesis** (the
   most expensive, quality-critical call).
3. **Apply the citation-noise fix** (prune the Sources list to cited-only; keep everything in the
   trace) and the **result-aware redundancy nudge** from Q6.
4. **Commit reference runs under `examples/`** so reviewers see canonical
   multi-step-vs-single-pass output without needing a local model.

## Project layout
See [`docs/ARCHITECTURE.md` §3](docs/ARCHITECTURE.md#3-planned-module-layout) for the full
module tree.
