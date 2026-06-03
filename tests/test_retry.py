"""Tests for retry logic."""

from __future__ import annotations

import pytest
from agent.retry import with_retry, RetryableError, check_http_response


class TestWithRetry:
    def test_succeeds_first_try(self):
        call_count = 0

        @with_retry(max_retries=3, base_delay=0.01)
        def succeed():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert succeed() == "ok"
        assert call_count == 1

    def test_retries_then_succeeds(self):
        call_count = 0

        @with_retry(max_retries=3, base_delay=0.01)
        def fail_twice():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RetryableError("transient")
            return "ok"

        assert fail_twice() == "ok"
        assert call_count == 3

    def test_exhausts_retries(self):
        @with_retry(max_retries=2, base_delay=0.01)
        def always_fail():
            raise RetryableError("permanent")

        with pytest.raises(RetryableError):
            always_fail()

    def test_non_retryable_not_retried(self):
        call_count = 0

        @with_retry(max_retries=3, base_delay=0.01)
        def raise_value_error():
            nonlocal call_count
            call_count += 1
            raise ValueError("not retryable")

        with pytest.raises(ValueError):
            raise_value_error()
        assert call_count == 1


class TestCheckHttpResponse:
    def test_200_ok(self):
        check_http_response(200)  # should not raise

    def test_429_retryable(self):
        with pytest.raises(RetryableError):
            check_http_response(429, "rate limited")

    def test_500_retryable(self):
        with pytest.raises(RetryableError):
            check_http_response(500, "server error")

    def test_400_not_retryable(self):
        with pytest.raises(RuntimeError):
            check_http_response(400, "bad request")
