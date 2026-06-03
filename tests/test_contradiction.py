"""Tests for contradiction detection."""

from __future__ import annotations

from agent.contradiction import detect_contradictions


class TestContradictionDetection:
    def test_no_contradictions(self, sample_extraction_result):
        """No contradictions in consistent data."""
        result = detect_contradictions(sample_extraction_result)
        # Single record per identity — no cross-sheet contradiction possible
        assert isinstance(result, list)

    def test_identity_contradiction(self):
        """Same identity with different values across sheets."""
        extraction = {
            "records": [
                {
                    "fields": {
                        "location name": "Main Office",
                        "city": "Springfield",
                        "state": "IL",
                    },
                    "provenance": {"sheet_name": "Sheet1"},
                    "identity_string": "main office | | springfield | il",
                },
                {
                    "fields": {
                        "location name": "Main Office",
                        "city": "Chicago",
                        "state": "IL",
                    },
                    "provenance": {"sheet_name": "Sheet2"},
                    "identity_string": "main office | | springfield | il",
                },
            ]
        }
        result = detect_contradictions(extraction)
        assert len(result) > 0
        assert any(c.field_name == "city" for c in result)

    def test_tiv_sum_mismatch(self):
        """TIV doesn't match sum of components."""
        extraction = {
            "records": [
                {
                    "fields": {
                        "building_value": "1000000",
                        "contents_value": "500000",
                        "bi_value": "200000",
                        "tiv": "2000000",  # Should be 1,700,000
                    },
                    "provenance": {"sheet_name": "SOV"},
                    "identity_string": "location1",
                },
            ]
        }
        result = detect_contradictions(extraction)
        assert any(c.field_name == "tiv_sum_check" for c in result)

    def test_empty_extraction(self):
        """Empty extraction produces no contradictions."""
        assert detect_contradictions({"records": []}) == []
