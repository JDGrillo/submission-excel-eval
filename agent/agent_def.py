"""Agent definition and tool registration using azure-ai-projects SDK."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (
    Agent,
    FunctionTool,
    ToolSet,
    FunctionDefinition,
)

from agent.config import load_config, get_credential
from agent.tools.deterministic_extractor import (
    extract_deterministic,
    TOOL_SCHEMA as DET_SCHEMA,
)
from agent.tools.cu_extractor import extract_with_cu, TOOL_SCHEMA as CU_SCHEMA
from agent.tools.pipeline_reader import (
    read_pipeline_output,
    TOOL_SCHEMA as READER_SCHEMA,
)
from agent.tools.auditor_tool import run_audit, TOOL_SCHEMA as AUDIT_SCHEMA
from agent.tools.reconciler import reconcile, TOOL_SCHEMA as RECONCILE_SCHEMA
from agent.tools.confidence import (
    compute_field_confidence,
    TOOL_SCHEMA as CONFIDENCE_SCHEMA,
)

# Map tool name → callable
TOOL_DISPATCH: dict[str, Callable[..., Any]] = {
    "extract_deterministic": extract_deterministic,
    "extract_with_cu": extract_with_cu,
    "read_pipeline_output": read_pipeline_output,
    "run_audit": run_audit,
    "reconcile": reconcile,
    "compute_field_confidence": compute_field_confidence,
}

TOOL_SCHEMAS = [
    DET_SCHEMA,
    CU_SCHEMA,
    READER_SCHEMA,
    AUDIT_SCHEMA,
    RECONCILE_SCHEMA,
    CONFIDENCE_SCHEMA,
]


def _load_prompt(filename: str) -> str:
    """Load prompt from agent/prompts/ directory."""
    path = Path(__file__).parent / "prompts" / filename
    return path.read_text(encoding="utf-8")


def create_agent() -> tuple[AIProjectClient, Agent]:
    """Create and configure the evaluation agent with all tools.

    Returns:
        (project_client, agent) tuple for managing agent lifecycle
    """
    config = load_config()
    credential = get_credential()

    project_client = AIProjectClient.from_connection_string(
        conn_str=config.azure_ai_project_connection_string,
        credential=credential,
    )

    # Build function tool definitions
    functions = [FunctionDefinition(**schema) for schema in TOOL_SCHEMAS]
    tool_set = ToolSet()
    tool_set.definitions = [FunctionTool(functions=functions)]

    # Load system prompt
    system_prompt = _load_prompt("system.md")

    # Create agent
    agent = project_client.agents.create_agent(
        model=config.azure_openai_model,
        name="submission-evaluation-agent",
        instructions=system_prompt,
        tool_set=tool_set,
    )

    return project_client, agent


def dispatch_tool_call(tool_name: str, arguments: dict[str, Any]) -> str:
    """Dispatch a tool call from the agent to the appropriate function.

    Args:
        tool_name: Name of the tool to call
        arguments: Arguments dict from the agent's tool call

    Returns:
        JSON string of the tool result
    """
    func = TOOL_DISPATCH.get(tool_name)
    if func is None:
        return json.dumps({"error": f"Unknown tool: {tool_name}"})

    try:
        result = func(**arguments)
        return json.dumps(result, default=str)
    except Exception as e:
        return json.dumps({"error": str(e), "tool": tool_name})


def cleanup_agent(project_client: AIProjectClient, agent: Agent) -> None:
    """Delete the agent after evaluation is complete."""
    project_client.agents.delete_agent(agent.id)
