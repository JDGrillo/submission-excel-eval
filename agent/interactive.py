"""Interactive evaluation session — chat-style follow-up questions."""

from __future__ import annotations

import json
import sys
from typing import Any

from agent.agent_def import create_agent, dispatch_tool_call, cleanup_agent
from agent.models.evaluation import EvaluationRun, Verdict


def run_interactive(result: EvaluationRun | None = None) -> None:
    """Run interactive session. Optionally receives a pre-computed evaluation result.

    Args:
        result: Pre-computed EvaluationRun, or None to run evaluation first.
    """
    if result is None:
        print("Running evaluation first...")
        from agent import evaluate

        result = evaluate()

    _print_banner(result)

    try:
        project_client, agent = create_agent()
        thread = project_client.agents.create_thread()

        # Seed context with evaluation summary
        context_msg = _build_context_message(result)
        project_client.agents.create_message(
            thread_id=thread.id,
            role="user",
            content=context_msg,
        )

        # Run initial context load silently
        from azure.ai.projects.models import RunStatus

        run = project_client.agents.create_run(
            thread_id=thread.id,
            agent_id=agent.id,
        )
        run = _poll_run(project_client, thread.id, run.id)

        print("\nReady. Ask questions about the evaluation (type 'quit' to exit).\n")

        while True:
            try:
                user_input = input("You> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n")
                break

            if not user_input:
                continue
            if user_input.lower() in ("quit", "exit", "q"):
                break

            # Handle built-in queries locally for speed
            local_response = _handle_local_query(user_input, result)
            if local_response:
                print(f"\nAgent> {local_response}\n")
                continue

            # Send to agent
            project_client.agents.create_message(
                thread_id=thread.id,
                role="user",
                content=user_input,
            )
            run = project_client.agents.create_run(
                thread_id=thread.id,
                agent_id=agent.id,
            )
            run = _poll_run(project_client, thread.id, run.id)

            if run.status == RunStatus.COMPLETED:
                messages = project_client.agents.list_messages(thread_id=thread.id)
                for msg in reversed(messages.data):
                    if msg.role == "assistant":
                        print(f"\nAgent> {msg.content[0].text.value}\n")
                        break
            else:
                print(f"\nAgent> (run ended with status: {run.status})\n")

        cleanup_agent(project_client, agent)
    except RuntimeError as e:
        print(f"Error starting interactive session: {e}", file=sys.stderr)
    except Exception as e:
        print(f"Interactive session error: {e}", file=sys.stderr)

    print("Session ended.")


def _print_banner(result: EvaluationRun) -> None:
    """Print session banner with evaluation summary."""
    print(f"\n{'='*60}")
    print("INTERACTIVE EVALUATION SESSION")
    print(f"{'='*60}")
    print(f"Run:         {result.run_id}")
    print(f"Confidence:  {result.overall_confidence:.1%}")
    print(f"Locations:   {len(result.locations)}")

    issues = sum(
        1
        for loc in result.locations
        for fe in loc.field_evaluations
        if fe.verdict in (Verdict.MISMATCH, Verdict.FABRICATED, Verdict.AMBIGUOUS)
    )
    print(f"Issues:      {issues}")
    print("\nExample questions:")
    print("  - Which locations have low confidence?")
    print("  - Why is field X flagged for location Y?")
    print("  - Show all fabrication alerts")
    print("  - Summarize mismatches")


def _build_context_message(result: EvaluationRun) -> str:
    """Build context message seeding the agent with evaluation data."""
    summary: dict[str, Any] = {
        "run_id": result.run_id,
        "overall_confidence": result.overall_confidence,
        "total_locations": len(result.locations),
        "warnings": result.warnings,
        "locations": [],
    }
    for loc in result.locations:
        loc_data = {
            "key": loc.location_key,
            "confidence": loc.confidence,
            "fields": [
                {
                    "name": fe.field_name,
                    "verdict": fe.verdict.value,
                    "confidence": fe.confidence,
                    "source_value": fe.source_value,
                    "pipeline_value": fe.pipeline_value,
                    "explanation": fe.explanation,
                }
                for fe in loc.field_evaluations
            ],
        }
        summary["locations"].append(loc_data)

    return (
        "Here is the complete evaluation result. Use this data to answer user questions:\n\n"
        f"```json\n{json.dumps(summary, indent=2, default=str)}\n```\n\n"
        "Acknowledge this data briefly and wait for user questions."
    )


def _handle_local_query(query: str, result: EvaluationRun) -> str | None:
    """Handle queries that can be answered from local data without LLM."""
    q = query.lower()

    if "low confidence" in q:
        low = [loc for loc in result.locations if loc.confidence < 0.7]
        if not low:
            return "All locations have confidence >= 70%."
        lines = [f"Low confidence locations ({len(low)}):"]
        for loc in sorted(low, key=lambda x: x.confidence):
            lines.append(f"  {loc.location_key}: {loc.confidence:.1%}")
        return "\n".join(lines)

    if "fabricat" in q:
        fabricated = []
        for loc in result.locations:
            for fe in loc.field_evaluations:
                if fe.verdict == Verdict.FABRICATED:
                    fabricated.append((loc.location_key, fe.field_name, fe.explanation))
        if not fabricated:
            return "No fabrication alerts found."
        lines = [f"Fabrication alerts ({len(fabricated)}):"]
        for loc_key, field, explanation in fabricated:
            lines.append(f"  [{loc_key}] {field}: {explanation}")
        return "\n".join(lines)

    if "mismatch" in q and "summar" in q:
        mismatches = []
        for loc in result.locations:
            for fe in loc.field_evaluations:
                if fe.verdict == Verdict.MISMATCH:
                    mismatches.append(
                        (
                            loc.location_key,
                            fe.field_name,
                            fe.source_value,
                            fe.pipeline_value,
                        )
                    )
        if not mismatches:
            return "No mismatches found."
        lines = [f"Mismatches ({len(mismatches)}):"]
        for loc_key, field, src, pipe in mismatches:
            lines.append(f"  [{loc_key}] {field}: agent={src} vs pipeline={pipe}")
        return "\n".join(lines)

    return None  # Defer to LLM


def _poll_run(project_client, thread_id: str, run_id: str):
    """Poll a run until terminal state, dispatching tool calls."""
    import time
    from azure.ai.projects.models import RunStatus, ToolOutput

    while True:
        run = project_client.agents.get_run(thread_id=thread_id, run_id=run_id)

        if run.status in (RunStatus.COMPLETED, RunStatus.FAILED):
            return run
        elif run.status == RunStatus.REQUIRES_ACTION:
            tool_outputs = []
            for tool_call in run.required_action.submit_tool_outputs.tool_calls:
                args = json.loads(tool_call.function.arguments)
                result_str = dispatch_tool_call(tool_call.function.name, args)
                tool_outputs.append(
                    ToolOutput(
                        tool_call_id=tool_call.id,
                        output=result_str,
                    )
                )
            project_client.agents.submit_tool_outputs(
                thread_id=thread_id,
                run_id=run_id,
                tool_outputs=tool_outputs,
            )
        else:
            time.sleep(1)
