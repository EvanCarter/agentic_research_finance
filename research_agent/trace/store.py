"""SQLite trace store + JSON export — the system of record for every run.

Two tables (docs/ARCHITECTURE.md §8): `runs` (one row per question) and `steps` (one
row per ReAct decision). We split timing into `llm_ms` (model thinking) and `tool_ms`
(API call) per step, because the practical question when a run feels slow is *where* the
time went — and on a local model it is almost always the model, not the web API.

`export_json` derives a readable per-run document from the same rows, so the SQLite DB
and the JSON can never disagree.
"""
from __future__ import annotations

import json
import sqlite3

_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS runs (
  run_id       TEXT PRIMARY KEY,
  ts_start     TEXT,
  ts_end       TEXT,
  question     TEXT,
  provider     TEXT,
  model        TEXT,
  num_steps    INTEGER,
  final_answer TEXT,
  llm_ms       INTEGER,   -- total model time (all decisions + synthesis)
  tool_ms      INTEGER,   -- total tool/API time
  total_ms     INTEGER,   -- wall-clock for the whole run
  error        TEXT
);
"""

_STEPS_DDL = """
CREATE TABLE IF NOT EXISTS steps (
  run_id      TEXT REFERENCES runs(run_id),
  idx         INTEGER,    -- step index (0-based)
  ts          TEXT,
  thought     TEXT,       -- the model's reasoning that step
  tool        TEXT,       -- selected tool, or 'finish'
  input_args  TEXT,       -- JSON: arguments passed to the tool
  observation TEXT,       -- the digest fed back into the next decision
  raw_output  TEXT,       -- JSON: the full ToolResult.raw payload
  sources     TEXT,       -- JSON: list of Source dicts retrieved this step
  llm_ms      INTEGER,    -- time the model took to produce this decision
  tool_ms     INTEGER,    -- time the tool/API call took (0 for non-tool steps)
  error       TEXT,
  PRIMARY KEY (run_id, idx)
);
"""


class TraceStore:
    def __init__(self, db_path: str = "traces.db") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        # WAL lets a concurrent reader (e.g. sqlite3 CLI) query while a run is writing.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(_RUNS_DDL)
        self._conn.execute(_STEPS_DDL)
        self._conn.commit()

    # --- run lifecycle ---
    def insert_run(self, run_id: str, ts_start: str, question: str, provider: str, model: str) -> None:
        self._conn.execute(
            "INSERT INTO runs (run_id, ts_start, question, provider, model) VALUES (?, ?, ?, ?, ?)",
            (run_id, ts_start, question, provider, model),
        )
        self._conn.commit()

    def insert_step(
        self,
        run_id: str,
        idx: int,
        ts: str,
        thought: str,
        tool: str,
        input_args: dict,
        observation: str,
        raw_output: dict,
        sources: list[dict],
        llm_ms: int,
        tool_ms: int,
        error: str | None,
    ) -> None:
        self._conn.execute(
            """INSERT OR REPLACE INTO steps
               (run_id, idx, ts, thought, tool, input_args, observation, raw_output, sources, llm_ms, tool_ms, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, idx, ts, thought, tool,
                json.dumps(input_args, default=str),
                observation,
                json.dumps(raw_output, default=str),
                json.dumps(sources, default=str),
                llm_ms, tool_ms, error,
            ),
        )
        self._conn.commit()

    def finalize_run(
        self,
        run_id: str,
        ts_end: str,
        num_steps: int,
        final_answer: str,
        llm_ms: int,
        tool_ms: int,
        total_ms: int,
        error: str | None = None,
    ) -> None:
        self._conn.execute(
            """UPDATE runs SET ts_end=?, num_steps=?, final_answer=?, llm_ms=?, tool_ms=?, total_ms=?, error=?
               WHERE run_id=?""",
            (ts_end, num_steps, final_answer, llm_ms, tool_ms, total_ms, error, run_id),
        )
        self._conn.commit()

    # --- export ---
    def export_json(self, run_id: str, path: str) -> None:
        """Write one run (metadata + ordered steps) as a readable JSON document."""
        run = self._conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise KeyError(f"no run {run_id!r} in {self.db_path}")
        steps = self._conn.execute(
            "SELECT * FROM steps WHERE run_id=? ORDER BY idx", (run_id,)
        ).fetchall()

        doc = dict(run)
        doc["steps"] = [self._decode_step(s) for s in steps]
        with open(path, "w") as f:
            json.dump(doc, f, indent=2)

    @staticmethod
    def _decode_step(row: sqlite3.Row) -> dict:
        s = dict(row)
        # Re-inflate the JSON columns so the export reads as nested data, not strings.
        for col in ("input_args", "raw_output", "sources"):
            try:
                s[col] = json.loads(s[col]) if s[col] else None
            except (TypeError, json.JSONDecodeError):
                pass
        return s

    def close(self) -> None:
        self._conn.close()
