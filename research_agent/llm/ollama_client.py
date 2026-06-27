"""Local LLM via Ollama's /api/chat endpoint.

Key design point (see docs/DECISIONS.md ADR-002): we pass `format=<json schema>` so
Ollama constrains generation to a valid object at the sampling layer. This works for
*any* model — it does not rely on the model having native tool-calling — which is what
makes a ReAct loop reliable on a local model and makes models swappable by one flag.

Transient connection drops (Ollama under memory pressure can disconnect mid-request) are
retried with backoff so one blip doesn't kill an otherwise-good multi-step run.
"""
from __future__ import annotations

import json
import time

import httpx

# Connection-level failures worth retrying (vs. a 4xx, which is our bug and is not retried).
_RETRYABLE = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.ReadTimeout,
    httpx.PoolTimeout,
    httpx.ConnectError,
    httpx.ConnectTimeout,
)


class OllamaError(RuntimeError):
    pass


class OllamaClient:
    def __init__(
        self,
        model: str,
        host: str = "http://localhost:11434",
        temperature: float = 0.0,
        seed: int = 42,
        timeout: float = 600.0,
        max_retries: int = 3,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.temperature = temperature
        self.seed = seed
        self.timeout = timeout
        self.max_retries = max_retries

    def complete(self, messages: list[dict], schema: dict | None = None) -> str:
        body: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": self.temperature, "seed": self.seed},
        }
        if schema is not None:
            body["format"] = schema

        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = httpx.post(f"{self.host}/api/chat", json=body, timeout=self.timeout)
            except _RETRYABLE as e:
                last_exc = e
                if attempt < self.max_retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                    raise OllamaError(
                        f"Could not reach Ollama at {self.host}. Is it running? "
                        f"Start it with `ollama serve` and pull the model with "
                        f"`ollama pull {self.model}`."
                    ) from e
                raise OllamaError(
                    f"Ollama connection failed after {self.max_retries} attempts: {e}"
                ) from e

            if resp.status_code >= 500 and attempt < self.max_retries - 1:
                last_exc = OllamaError(f"Ollama {resp.status_code}")
                time.sleep(1.5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise OllamaError(f"Ollama returned {resp.status_code}: {resp.text[:300]}")
            return resp.json().get("message", {}).get("content", "")

        raise OllamaError(f"Ollama call failed: {last_exc}")

    def complete_json(self, messages: list[dict], schema: dict) -> dict:
        content = self.complete(messages, schema=schema)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Constrained decoding should make this unreachable, but salvage the largest
            # {...} span as a last resort rather than crashing the whole run.
            start, end = content.find("{"), content.rfind("}")
            if start != -1 and end != -1 and end > start:
                return json.loads(content[start : end + 1])
            raise OllamaError(f"Model did not return valid JSON: {content[:300]!r}")
