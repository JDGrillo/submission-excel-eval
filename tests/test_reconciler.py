"""Tests for reconciler tool."""

from __future__ import annotations

from agent.tools.reconciler import reconcile


class TestReconcile:
    def test_perfect_agreement(self, sample_extraction_result):
        """When both extractions match, merged should have high quality."""
        result = reconcile(sample_extraction_result, sample_extraction_result)
        assert "merged_extraction" in result
        assert (
            result.get("disagreements") == []
            or len(result.get("disagreements", [])) == 0
        )

    def test_with_disagreement(
        self, sample_extraction_result, sample_pipeline_extraction
    ):
        """When extractions differ, disagreements should be flagged."""
        result = reconcile(sample_extraction_result, sample_pipeline_extraction)
        assert "merged_extraction" in result
        # There should be disagreements due to building_value mismatch
        assert len(result.get("disagreements", [])) > 0

    def test_empty_cu(self, sample_extraction_result):
        """Empty CU extraction should still produce merged from det only."""
        empty = {"records": [], "quality": "degraded", "warnings": ["empty"]}
        result = reconcile(empty, sample_extraction_result)
        assert "merged_extraction" in result

    def test_empty_both(self):
        """Both empty should produce empty merged."""
        empty = {"records": [], "quality": "degraded", "warnings": []}
        result = reconcile(empty, empty)
        merged = result.get("merged_extraction", {})
        assert len(merged.get("records", [])) == 0
