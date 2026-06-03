"""Tests for deterministic extractor tool (requires src/ available)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class TestExtractDeterministic:
    def test_file_not_found(self):
        from agent.tools.deterministic_extractor import extract_deterministic

        result = extract_deterministic("/nonexistent/file.xlsx", mode="workbook")
        assert "error" in result

    def test_invalid_extension(self, tmp_path):
        fake_file = tmp_path / "test.txt"
        fake_file.write_text("not excel")
        from agent.tools.deterministic_extractor import extract_deterministic

        result = extract_deterministic(str(fake_file), mode="workbook")
        assert "error" in result

    @pytest.mark.skipif(
        not (FIXTURES_DIR / "sample.xlsx").exists(),
        reason="No sample.xlsx fixture available",
    )
    def test_with_sample_file(self):
        from agent.tools.deterministic_extractor import extract_deterministic

        result = extract_deterministic(
            str(FIXTURES_DIR / "sample.xlsx"), mode="workbook"
        )
        assert "error" not in result
        assert "records" in result
