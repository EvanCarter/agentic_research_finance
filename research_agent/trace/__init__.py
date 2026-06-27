"""Structured tracing: every run is persisted to SQLite (queryable) with an optional
JSON export. See docs/ARCHITECTURE.md §8 and docs/DECISIONS.md ADR-004."""
from .store import TraceStore
from .tracer import Tracer

__all__ = ["TraceStore", "Tracer"]
