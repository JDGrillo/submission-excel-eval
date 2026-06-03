"""Tests for report generation."""

from __future__ import annotations

from datetime import datetime

from agent.models.evaluation import (
    EvaluationRun,
    FieldEvaluation,
    LocationEvaluation,
    Verdict,
)
from agent.reports import write_reports


class TestWriteReports:
    def _make_result(self):
        return EvaluationRun(
            run_id="test123",
            timestamp=datetime(2026, 6, 1, 12, 0, 0),
            input_paths=["input/test.xlsx"],
            output_path="output",
            locations=[
                LocationEvaluation(
                    location_key="loc1",
                    identity_string="main office | 123 main | springfield | il",
                    field_evaluations=[
                        FieldEvaluation(
                            field_name="building_value",
                            source_value="1000000",
                            pipeline_value="1000000",
                            agent_value="1000000",
                            confidence=1.0,
                            verdict=Verdict.MATCH,
                            explanation="All sources agree",
                        ),
                        FieldEvaluation(
                            field_name="city",
                            source_value="Springfield",
                            pipeline_value="Springfild",
                            agent_value="Springfield",
                            confidence=0.6,
                            verdict=Verdict.MISMATCH,
                            explanation="Typo in pipeline output",
                        ),
                    ],
                    confidence=0.6,
                ),
            ],
            overall_confidence=0.6,
            warnings=["Test warning"],
        )

    def test_writes_json_and_md(self, tmp_report_dir):
        result = self._make_result()
        run_dir = write_reports(result, tmp_report_dir)
        assert run_dir.exists()
        assert (run_dir / "evaluation.json").exists()
        assert (run_dir / "evaluation.md").exists()

    def test_json_parseable(self, tmp_report_dir):
        import json

        result = self._make_result()
        run_dir = write_reports(result, tmp_report_dir)
        data = json.loads((run_dir / "evaluation.json").read_text())
        assert data["run_id"] == "test123"
        assert len(data["locations"]) == 1

    def test_md_contains_flagged(self, tmp_report_dir):
        result = self._make_result()
        run_dir = write_reports(result, tmp_report_dir)
        md = (run_dir / "evaluation.md").read_text()
        assert "MISMATCH" in md or "mismatch" in md
        assert "building_value" in md or "city" in md
