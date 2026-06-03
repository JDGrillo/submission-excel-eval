"""Evaluation data models."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Verdict(str, Enum):
    MATCH = "match"
    MISMATCH = "mismatch"
    AMBIGUOUS = "ambiguous"
    FABRICATED = "fabricated"


class FieldEvaluation(BaseModel):
    field_name: str
    source_value: Any = None
    pipeline_value: Any = None
    agent_value: Any = None
    confidence: float = Field(ge=0.0, le=1.0)
    verdict: Verdict
    explanation: str = ""


class LocationEvaluation(BaseModel):
    location_key: str
    identity_string: str
    match_score: float = Field(ge=0.0, le=100.0, default=0.0)
    field_evaluations: list[FieldEvaluation] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)


class EvaluationRun(BaseModel):
    run_id: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    input_paths: list[str] = Field(default_factory=list)
    output_path: str = ""
    locations: list[LocationEvaluation] = Field(default_factory=list)
    overall_confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    warnings: list[str] = Field(default_factory=list)
