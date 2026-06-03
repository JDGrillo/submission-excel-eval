"""Shared test fixtures — mock Azure services, sample data."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_extraction_result():
    """Minimal ExtractionResult dict for testing."""
    return {
        "method": "deterministic",
        "records": [
            {
                "fields": {
                    "location name": "Main Office",
                    "street address": "123 Main St",
                    "city": "Springfield",
                    "state": "IL",
                    "building_value": "1000000",
                    "contents_value": "500000",
                    "tiv": "1500000",
                },
                "provenance": {
                    "source_file": "test.xlsx",
                    "sheet_name": "SOV",
                    "cell_ref": "A2",
                },
                "identity_string": "main office | 123 main st | springfield | il",
            },
            {
                "fields": {
                    "location name": "Warehouse",
                    "street address": "456 Oak Ave",
                    "city": "Springfield",
                    "state": "IL",
                    "building_value": "2000000",
                    "contents_value": "750000",
                    "tiv": "2750000",
                },
                "provenance": {
                    "source_file": "test.xlsx",
                    "sheet_name": "SOV",
                    "cell_ref": "A3",
                },
                "identity_string": "warehouse | 456 oak ave | springfield | il",
            },
        ],
        "quality": "full",
        "source_sheets": ["SOV"],
        "warnings": [],
    }


@pytest.fixture
def sample_pipeline_extraction():
    """Pipeline output extraction with one mismatch."""
    return {
        "method": "deterministic",
        "records": [
            {
                "fields": {
                    "location name": "Main Office",
                    "street address": "123 Main St",
                    "city": "Springfield",
                    "state": "IL",
                    "building_value": "1000000",
                    "contents_value": "500000",
                    "tiv": "1500000",
                },
                "provenance": {"source_file": "output/flat.xlsx"},
                "identity_string": "main office | 123 main st | springfield | il",
            },
            {
                "fields": {
                    "location name": "Warehouse",
                    "street address": "456 Oak Ave",
                    "city": "Springfield",
                    "state": "IL",
                    "building_value": "2100000",  # MISMATCH: 2.1M vs 2.0M
                    "contents_value": "750000",
                    "tiv": "2850000",  # MISMATCH
                },
                "provenance": {"source_file": "output/flat.xlsx"},
                "identity_string": "warehouse | 456 oak ave | springfield | il",
            },
        ],
        "quality": "full",
        "source_sheets": [],
        "warnings": [],
    }


@pytest.fixture
def mock_azure_credential():
    """Mock DefaultAzureCredential that returns a fake token."""
    with patch("agent.config.DefaultAzureCredential") as mock:
        cred = MagicMock()
        cred.get_token.return_value = MagicMock(token="fake-token")
        mock.return_value = cred
        yield cred


@pytest.fixture
def mock_config(monkeypatch):
    """Set required env vars for AgentConfig loading."""
    monkeypatch.setenv("AZURE_AI_PROJECT_CONNECTION_STRING", "endpoint;key;project")
    monkeypatch.setenv(
        "AZURE_CONTENT_UNDERSTANDING_ENDPOINT",
        "https://fake-cu.cognitiveservices.azure.com",
    )
    monkeypatch.setenv("AZURE_OPENAI_MODEL", "gpt-4o")


@pytest.fixture
def tmp_report_dir(tmp_path):
    """Temporary directory for report output."""
    return tmp_path / "reports"
