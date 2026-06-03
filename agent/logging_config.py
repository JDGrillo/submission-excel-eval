"""Structured logging configuration for the evaluation agent."""

from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any


class JSONFormatter(logging.Formatter):
    """JSON-structured log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        log_data = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
        # Include extra fields
        for key in (
            "tool",
            "duration_ms",
            "input_hash",
            "document",
            "field",
            "operation",
        ):
            if hasattr(record, key):
                log_data[key] = getattr(record, key)
        return json.dumps(log_data, default=str)


def configure_logging(level: str = "INFO", json_output: bool = True) -> None:
    """Configure structured logging for the agent.

    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR)
        json_output: If True, output JSON-formatted logs
    """
    root = logging.getLogger("agent")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove existing handlers
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stderr)
    if json_output:
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
    root.addHandler(handler)


class ToolTracer:
    """Context manager for tracing tool invocations."""

    def __init__(self, tool_name: str, **context: Any):
        self.tool_name = tool_name
        self.context = context
        self.logger = logging.getLogger(f"agent.tools.{tool_name}")
        self.start_time: float = 0

    def __enter__(self) -> "ToolTracer":
        self.start_time = time.perf_counter()
        self.logger.debug(
            "Tool invoked: %s",
            self.tool_name,
            extra={"tool": self.tool_name, "operation": "start", **self.context},
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        duration_ms = (time.perf_counter() - self.start_time) * 1000
        if exc_type:
            self.logger.error(
                "Tool failed: %s (%s)",
                self.tool_name,
                exc_val,
                extra={
                    "tool": self.tool_name,
                    "duration_ms": duration_ms,
                    "operation": "error",
                },
            )
        else:
            self.logger.info(
                "Tool completed: %s (%.1fms)",
                self.tool_name,
                duration_ms,
                extra={
                    "tool": self.tool_name,
                    "duration_ms": duration_ms,
                    "operation": "complete",
                },
            )


class TokenTracker:
    """Track token usage across LLM calls."""

    def __init__(self):
        self.total_prompt_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.calls: int = 0
        self.logger = logging.getLogger("agent.tokens")

    def record(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Record token usage from a single LLM call."""
        self.total_prompt_tokens += prompt_tokens
        self.total_completion_tokens += completion_tokens
        self.calls += 1
        self.logger.info(
            "LLM call #%d: %d prompt + %d completion tokens",
            self.calls,
            prompt_tokens,
            completion_tokens,
        )

    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_completion_tokens

    def summary(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.total_prompt_tokens,
            "completion_tokens": self.total_completion_tokens,
            "total_tokens": self.total_tokens,
        }
