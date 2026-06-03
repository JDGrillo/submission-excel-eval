"""Tests for CU extractor tool (mocked — no real Azure calls)."""

from __future__ import annotations

from unittest.mock import patch, MagicMock

import pytest


class TestExtractWithCu:
    def test_file_not_found(self, mock_config):
        from agent.tools.cu_extractor import extract_with_cu

        result = extract_with_cu("/nonexistent/file.xlsx", doc_type="excel")
        assert "error" in result
        assert "not found" in result["error"].lower()

    def test_invalid_doc_type(self, mock_config, tmp_path):
        fake = tmp_path / "test.xlsx"
        fake.write_bytes(b"fake")
        from agent.tools.cu_extractor import extract_with_cu

        result = extract_with_cu(str(fake), doc_type="word")
        assert "error" in result

    def test_extension_mismatch(self, mock_config, tmp_path):
        fake = tmp_path / "test.pdf"
        fake.write_bytes(b"fake")
        from agent.tools.cu_extractor import extract_with_cu

        result = extract_with_cu(str(fake), doc_type="excel")
        assert "error" in result

    @patch("agent.tools.cu_extractor.ContentUnderstandingClient")
    def test_successful_extraction(self, mock_client_cls, mock_config, tmp_path):
        fake = tmp_path / "test.xlsx"
        fake.write_bytes(b"fake excel content")

        # Mock CU response
        mock_client = MagicMock()
        mock_client.analyze.return_value = {
            "documents": [
                {
                    "fields": {
                        "Location Name": {"value": "Main Office"},
                        "Address": {"value": "123 Main St"},
                        "City": {"value": "Springfield"},
                        "State": {"value": "IL"},
                    }
                }
            ]
        }
        mock_client_cls.return_value = mock_client

        from agent.tools.cu_extractor import extract_with_cu

        result = extract_with_cu(str(fake), doc_type="excel")
        assert "error" not in result
        assert "records" in result
        assert len(result["records"]) > 0
