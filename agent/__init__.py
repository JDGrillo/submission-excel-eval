"""Submission Evaluation Agent — independent evaluation of extraction pipelines."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent.models.evaluation import EvaluationRun


def evaluate(
    input_paths: list[str | Path] | None = None,
    pipeline_output_path: str | Path | None = None,
    report_dir: str | Path | None = None,
) -> "EvaluationRun":
    """Run the evaluation agent against source documents.

    Args:
        input_paths: Paths to source documents. Auto-discovers from input/ if None.
        pipeline_output_path: Path to pipeline output directory. Defaults to output/.
        report_dir: Where to write reports. If None, no reports written to disk.

    Returns:
        EvaluationRun with per-location, per-field evaluations.

    Raises:
        RuntimeError: If required Azure credentials are not configured.
    """
    from agent.core import evaluate as _evaluate

    # Auto-discover inputs
    if input_paths is None:
        input_dir = Path("input")
        if not input_dir.exists():
            raise FileNotFoundError(
                "No input_paths provided and input/ directory not found"
            )
        input_paths = sorted(
            str(p)
            for p in input_dir.iterdir()
            if p.suffix.lower() in (".xlsx", ".pdf", ".xls")
        )
        if not input_paths:
            raise FileNotFoundError("No .xlsx or .pdf files found in input/")

    # Normalize paths to strings
    resolved = [str(Path(p).resolve()) for p in input_paths]

    # Defaults
    output_dir = (
        str(Path(pipeline_output_path).resolve()) if pipeline_output_path else "output"
    )
    reports_dir = str(Path(report_dir).resolve()) if report_dir else "reports"

    # Validate credentials early
    try:
        from agent.config import load_config

        load_config()
    except Exception as e:
        raise RuntimeError(
            f"Agent configuration error: {e}\n"
            "Ensure these env vars are set:\n"
            "  AZURE_AI_PROJECT_CONNECTION_STRING\n"
            "  AZURE_CONTENT_UNDERSTANDING_ENDPOINT"
        ) from e

    return _evaluate(
        input_paths=resolved, output_dir=output_dir, reports_dir=reports_dir
    )


__all__ = ["evaluate"]
