"""Configuration loading for the agent."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from .models.config import AgentConfig

if TYPE_CHECKING:
    from azure.identity import DefaultAzureCredential


def load_config() -> AgentConfig:
    """Load AgentConfig from environment variables.

    Supports .env files via python-dotenv. Field names are uppercased
    to form env var names (e.g. azure_openai_model -> AZURE_OPENAI_MODEL).
    """
    load_dotenv()

    fields = AgentConfig.model_fields
    values: dict[str, str] = {}

    for name, info in fields.items():
        env_val = os.environ.get(name.upper())
        if env_val is not None:
            values[name] = env_val
        elif info.is_required():
            raise ValueError(
                f"Required environment variable {name.upper()} is not set."
            )

    return AgentConfig(**values)


def get_credential() -> "DefaultAzureCredential":
    """Return an Azure DefaultAzureCredential instance."""
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential()
