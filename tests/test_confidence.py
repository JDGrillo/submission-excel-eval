"""Tests for confidence scoring tool."""

from __future__ import annotations

from agent.tools.confidence import (
    compute_field_confidence,
    compute_location_confidence,
    compute_run_confidence,
)


class TestComputeFieldConfidence:
    def test_all_agree(self):
        result = compute_field_confidence(
            cu_value="100", det_value="100", pipeline_value="100"
        )
        assert result["score"] == 1.0

    def test_two_of_three_agree(self):
        result = compute_field_confidence(
            cu_value="100", det_value="100", pipeline_value="200"
        )
        assert 0.3 < result["score"] < 0.8

    def test_none_agree(self):
        result = compute_field_confidence(
            cu_value="100", det_value="200", pipeline_value="300"
        )
        assert result["score"] == 0.0

    def test_single_source(self):
        result = compute_field_confidence(cu_value="100")
        assert result["score"] == 0.5

    def test_no_sources(self):
        result = compute_field_confidence()
        assert result["score"] == 0.0

    def test_numeric_tolerance(self):
        # 1000000 vs 1000000.5 should agree within tolerance
        result = compute_field_confidence(
            cu_value="1000000", det_value="1000000.5", pipeline_value="1000000"
        )
        assert result["score"] == 1.0

    def test_llm_boost(self):
        result = compute_field_confidence(
            cu_value="A", det_value="B", llm_verdict="confirmed"
        )
        assert result["score"] > 0.5

    def test_llm_fabricated(self):
        result = compute_field_confidence(
            cu_value="A", det_value="A", pipeline_value="A", llm_verdict="fabricated"
        )
        assert result["score"] < 1.0


class TestLocationConfidence:
    def test_min_of_fields(self):
        assert compute_location_confidence([0.9, 0.8, 0.7]) == 0.7

    def test_empty(self):
        assert compute_location_confidence([]) == 0.0


class TestRunConfidence:
    def test_mean_of_locations(self):
        assert compute_run_confidence([1.0, 0.5]) == 0.75

    def test_empty(self):
        assert compute_run_confidence([]) == 0.0
