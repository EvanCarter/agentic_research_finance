#!/usr/bin/env python3
"""CLI entry point.

Usage:
    uv run agent.py "What is Basel III?"
    python agent.py "Summarize recent papers on credit risk modeling" --verbose

This is a thin shim; all logic lives in the research_agent package.
"""
from research_agent.cli import main

if __name__ == "__main__":
    main()
