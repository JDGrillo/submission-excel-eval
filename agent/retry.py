"""Retry logic with exponential backoff for Azure API calls."""

from __future__ import annotations

import functools
import logging
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Defaults
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_DELAY = 1.0
DEFAULT_MAX_DELAY = 8.0
DEFAULT_TIMEOUT = 60.0

# Retryable HTTP status codes
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class RetryableError(Exception):
    """Error that should trigger a retry."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def with_retry(
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_BASE_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
    retryable_exceptions: tuple[type[Exception], ...] = (
        RetryableError,
        TimeoutError,
        ConnectionError,
    ),
):
    """Decorator: retry with exponential backoff.

    Args:
        max_retries: Maximum number of attempts
        base_delay: Initial delay in seconds
        max_delay: Maximum delay cap
        retryable_exceptions: Exception types that trigger retry
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception: Exception | None = None

            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as e:
                    last_exception = e
                    if attempt < max_retries - 1:
                        delay = min(base_delay * (2**attempt), max_delay)
                        logger.warning(
                            "Retry %d/%d for %s: %s (waiting %.1fs)",
                            attempt + 1,
                            max_retries,
                            func.__name__,
                            e,
                            delay,
                        )
                        time.sleep(delay)
                    else:
                        logger.error(
                            "All %d retries exhausted for %s: %s",
                            max_retries,
                            func.__name__,
                            e,
                        )

            raise last_exception  # type: ignore[misc]

        return wrapper

    return decorator


def check_http_response(status_code: int, body: str = "") -> None:
    """Raise RetryableError for retryable HTTP status codes.

    Args:
        status_code: HTTP response status code
        body: Response body for error context

    Raises:
        RetryableError: For retryable status codes (429, 5xx)
        RuntimeError: For non-retryable client errors (4xx)
    """
    if 200 <= status_code < 300:
        return

    if status_code in RETRYABLE_STATUS_CODES:
        raise RetryableError(
            f"HTTP {status_code}: {body[:200]}",
            status_code=status_code,
        )

    if 400 <= status_code < 500:
        raise RuntimeError(f"Client error HTTP {status_code}: {body[:500]}")

    raise RuntimeError(f"Unexpected HTTP {status_code}: {body[:200]}")
