"""Data models for the submission evaluation agent."""

from .config import AgentConfig
from .extraction import (
    ExtractionMethod,
    ExtractionQuality,
    ExtractionResult,
    ExtractedRecord,
    Provenance,
)
from .evaluation import (
    EvaluationRun,
    FieldEvaluation,
    LocationEvaluation,
    Verdict,
)

__all__ = [
    "AgentConfig",
    "EvaluationRun",
    "ExtractedRecord",
    "ExtractionMethod",
    "ExtractionQuality",
    "ExtractionResult",
    "FieldEvaluation",
    "LocationEvaluation",
    "Provenance",
    "Verdict",
]
