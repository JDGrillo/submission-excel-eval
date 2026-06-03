"""Agent configuration model."""

from pydantic import BaseModel, Field


class AgentConfig(BaseModel):
    """Configuration for the submission evaluation agent."""

    azure_ai_project_connection_string: str
    azure_content_understanding_endpoint: str
    azure_openai_model: str = "gpt-4o"
    match_threshold: float = Field(default=85.0, ge=0.0, le=100.0)
    numeric_tolerance_abs: float = Field(default=1.0, ge=0.0)
    numeric_tolerance_rel: float = Field(default=0.01, ge=0.0)
    confidence_llm_boost: float = Field(default=0.3, ge=0.0, le=1.0)
