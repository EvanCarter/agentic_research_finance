"""Configuration: environment + runtime knobs.

Loads `.env` automatically so `FRED_API_KEY` (and optional overrides) are picked up
without the reviewer exporting anything by hand.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

# Load .env from the current working directory (no-op if absent).
load_dotenv()

# Default model is what is installed on the dev machine. Fully overridable via
# OLLAMA_MODEL or the --model flag. Reviewers low on RAM can point this at a smaller
# model (e.g. gemma3:4b, llama3.2:3b) with no code changes.
DEFAULT_MODEL = "gemma4:12b"
DEFAULT_HOST = "http://localhost:11434"


@dataclass
class Config:
    model: str = field(default_factory=lambda: os.environ.get("OLLAMA_MODEL", DEFAULT_MODEL))
    host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", DEFAULT_HOST))
    fred_api_key: str | None = field(default_factory=lambda: os.environ.get("FRED_API_KEY"))

    # Agent loop
    max_steps: int = 6

    # LLM decoding — temp 0 + fixed seed for near-deterministic decisions.
    temperature: float = 0.0
    seed: int = 42

    # Timeouts (seconds). A local model can be slow on CPU, so the LLM timeout is generous.
    request_timeout: float = 30.0
    llm_timeout: float = 600.0

    # Toggles
    use_fred: bool = True
    use_edgar: bool = True
    verbose: bool = False
