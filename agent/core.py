"""Core evaluation orchestration — runs the full evaluation pipeline."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from azure.ai.projects.models import (
    RunStatus,
    ToolOutput,
)

from agent.agent_def import create_agent, dispatch_tool_call, cleanup_agent
from agent.config import load_config
from agent.models.evaluation import (
    EvaluationRun,
    FieldEvaluation,
    LocationEvaluation,
    Verdict,
)
from agent.tools.confidence import (
    compute_field_confidence,
    compute_location_confidence,
    compute_run_confidence,
)
from agent.contradiction import detect_contradictions
from agent.tools.reconciler import reconcile
from agent.tools.deterministic_extractor import extract_deterministic
from agent.tools.cu_extractor import extract_with_cu
from agent.tools.pipeline_reader import read_pipeline_output
from agent.tools.auditor_tool import run_audit


def evaluate(
    input_paths: list[str],
    output_dir: str = "output",
    reports_dir: str = "reports",
) -> EvaluationRun:
    """Run the full evaluation pipeline.

    Steps:
    1. Extract from source docs (CU + deterministic)
    2. Reconcile dual extractions
    3. Read pipeline output
    4. Cross-validate via auditor
    5. LLM judgment on disagreements
    6. Confidence scoring
    7. Assemble EvaluationRun

    Args:
        input_paths: Paths to source documents (Excel, PDF)
        output_dir: Directory with pipeline output .xlsx
        reports_dir: Directory with pipeline audit reports

    Returns:
        EvaluationRun with complete evaluation results
    """
    config = load_config()
    run_id = str(uuid.uuid4())[:8]
    warnings: list[str] = []

    # --- Step 1: Dual extraction ---
    excel_files = [p for p in input_paths if p.lower().endswith(".xlsx")]

    # Deterministic extraction (Excel only)
    det_result = None
    if excel_files:
        det_result = extract_deterministic(excel_files[0], mode="workbook")
        if "error" in det_result:
            warnings.append(f"Deterministic extraction failed: {det_result['error']}")
            det_result = None

    # CU extraction (all files)
    cu_result = None
    for path in input_paths:
        doc_type = "pdf" if path.lower().endswith(".pdf") else "excel"
        cu_result = extract_with_cu(path, doc_type=doc_type)
        if "error" in cu_result:
            warnings.append(f"CU extraction failed for {path}: {cu_result['error']}")
            cu_result = None
        # Use first successful extraction
        if cu_result and "error" not in cu_result:
            break

    # --- Step 2: Reconcile ---
    if cu_result and det_result:
        reconciliation = reconcile(cu_result, det_result)
        merged_extraction = reconciliation.get(
            "merged_extraction", cu_result or det_result
        )
        disagreements = reconciliation.get("disagreements", [])
    elif cu_result:
        merged_extraction = cu_result
        disagreements = []
        warnings.append("No deterministic extraction — using CU only")
    elif det_result:
        merged_extraction = det_result
        disagreements = []
        warnings.append("No CU extraction — using deterministic only")
    else:
        return EvaluationRun(
            run_id=run_id,
            timestamp=datetime.utcnow(),
            input_paths=input_paths,
            warnings=["All extraction methods failed"],
            overall_confidence=0.0,
        )

    # --- Step 3: Read pipeline output ---
    pipeline_data = read_pipeline_output(output_dir, reports_dir)
    pipeline_extraction = pipeline_data.get("output_extraction")

    # --- Step 4: Cross-validate ---
    audit_result = None
    if pipeline_extraction:
        audit_result = run_audit(merged_extraction, pipeline_extraction)

    # --- Step 4b: Contradiction detection ---
    contradictions = detect_contradictions(merged_extraction)
    if contradictions:
        warnings.append(f"{len(contradictions)} intra-source contradiction(s) detected")

    # --- Step 5: LLM judgment on disagreements ---
    llm_verdicts: dict[str, dict[str, str]] = {}

    if disagreements:
        llm_verdicts = _run_agent_judgment(disagreements, config)

    # --- Step 6: Confidence scoring ---
    locations: list[LocationEvaluation] = _build_location_evaluations(
        merged_extraction=merged_extraction,
        pipeline_extraction=pipeline_extraction,
        cu_result=cu_result,
        det_result=det_result,
        audit_result=audit_result,
        llm_verdicts=llm_verdicts,
    )

    # --- Step 7: Assemble result ---
    location_scores = [loc.confidence for loc in locations]
    overall = compute_run_confidence(location_scores)

    return EvaluationRun(
        run_id=run_id,
        timestamp=datetime.utcnow(),
        input_paths=input_paths,
        output_path=output_dir,
        locations=locations,
        overall_confidence=overall,
        warnings=warnings,
    )


def _run_agent_judgment(
    disagreements: list[dict[str, Any]],
    config: Any,  # noqa: ARG001 - reserved for future config-driven judgment
) -> dict[str, dict[str, str]]:
    """Use the agent's LLM to judge ambiguous field disagreements.

    Returns:
        {location_key: {field_name: verdict_string}}
    """
    verdicts: dict[str, dict[str, str]] = {}

    try:
        project_client, agent = create_agent()
        thread = project_client.agents.create_thread()

        # Build judgment prompt from template
        judgment_template = (
            Path(__file__).parent / "prompts" / "judgment.md"
        ).read_text(encoding="utf-8")

        # Batch disagreements into a single message
        batch_text = "Please evaluate these field disagreements:\n\n"
        for d in disagreements:
            field_text = judgment_template.format(
                field_name=d.get("field", "unknown"),
                location_key=d.get("location_key", "unknown"),
                cu_value=d.get("cu_value", "N/A"),
                det_value=d.get("det_value", "N/A"),
                pipeline_value=d.get("pipeline_value", "N/A"),
                source_context=d.get("source_context", "Not available"),
            )
            batch_text += f"---\n{field_text}\n"

        # Send to agent
        project_client.agents.create_message(
            thread_id=thread.id,
            role="user",
            content=batch_text,
        )

        # Run agent
        run = project_client.agents.create_run(
            thread_id=thread.id,
            agent_id=agent.id,
        )

        # Poll until complete, handle tool calls
        run = _poll_run(project_client, thread.id, run.id)

        # Parse response
        if run.status == RunStatus.COMPLETED:
            messages = project_client.agents.list_messages(thread_id=thread.id)
            for msg in reversed(messages.data):
                if msg.role == "assistant":
                    verdicts = _parse_judgment_response(
                        msg.content[0].text.value, disagreements
                    )
                    break

        cleanup_agent(project_client, agent)
    except (OSError, ValueError, RuntimeError):
        # LLM failure is non-fatal — proceed without judgments
        pass

    return verdicts


def _poll_run(project_client, thread_id: str, run_id: str):
    """Poll a run until terminal state, dispatching tool calls."""
    import time

    while True:
        run = project_client.agents.get_run(thread_id=thread_id, run_id=run_id)

        if run.status == RunStatus.COMPLETED:
            return run
        elif run.status == RunStatus.FAILED:
            return run
        elif run.status == RunStatus.REQUIRES_ACTION:
            tool_outputs = []
            for tool_call in run.required_action.submit_tool_outputs.tool_calls:
                args = json.loads(tool_call.function.arguments)
                result = dispatch_tool_call(tool_call.function.name, args)
                tool_outputs.append(
                    ToolOutput(
                        tool_call_id=tool_call.id,
                        output=result,
                    )
                )

            project_client.agents.submit_tool_outputs(
                thread_id=thread_id,
                run_id=run_id,
                tool_outputs=tool_outputs,
            )
        else:
            time.sleep(1)


def _parse_judgment_response(
    response_text: str, disagreements: list[dict]
) -> dict[str, dict[str, str]]:
    """Parse LLM judgment response into structured verdicts."""
    verdicts: dict[str, dict[str, str]] = {}

    try:
        data = json.loads(response_text)
        if isinstance(data, list):
            for item, d in zip(data, disagreements):
                loc = d.get("location_key", "unknown")
                field = d.get("field", "unknown")
                verdicts.setdefault(loc, {})[field] = item.get("verdict", "ambiguous")
        elif isinstance(data, dict):
            if disagreements:
                d = disagreements[0]
                loc = d.get("location_key", "unknown")
                field = d.get("field", "unknown")
                verdicts.setdefault(loc, {})[field] = data.get("verdict", "ambiguous")
    except json.JSONDecodeError:
        pass

    return verdicts


def _build_location_evaluations(
    merged_extraction: dict[str, Any],
    pipeline_extraction: dict[str, Any] | None,
    cu_result: dict[str, Any] | None,
    det_result: dict[str, Any] | None,
    audit_result: (
        dict[str, Any] | None
    ),  # noqa: ARG001 - reserved for audit-based adjustments
    llm_verdicts: dict[str, dict[str, str]],
) -> list[LocationEvaluation]:
    """Build LocationEvaluation objects from all data sources."""
    locations: list[LocationEvaluation] = []

    records = merged_extraction.get("records", [])

    for record in records:
        fields = record.get("fields", {})
        identity = record.get("identity_string", "")
        location_key = identity or str(len(locations))

        field_evals: list[FieldEvaluation] = []
        field_scores: list[float] = []

        for field_name, agent_value in fields.items():
            cu_val = _get_field_from_result(cu_result, identity, field_name)
            det_val = _get_field_from_result(det_result, identity, field_name)
            pipe_val = (
                _get_field_from_result(pipeline_extraction, identity, field_name)
                if pipeline_extraction
                else None
            )

            llm_v = llm_verdicts.get(location_key, {}).get(field_name)

            conf = compute_field_confidence(
                cu_value=cu_val,
                det_value=det_val,
                pipeline_value=pipe_val,
                llm_verdict=llm_v,
            )
            score = conf["score"]
            field_scores.append(score)

            verdict = _determine_verdict(agent_value, pipe_val, score, llm_v)

            field_evals.append(
                FieldEvaluation(
                    field_name=field_name,
                    source_value=agent_value,
                    pipeline_value=pipe_val,
                    agent_value=agent_value,
                    confidence=score,
                    verdict=verdict,
                    explanation=conf["basis"],
                )
            )

        loc_confidence = compute_location_confidence(field_scores)
        locations.append(
            LocationEvaluation(
                location_key=location_key,
                identity_string=identity,
                field_evaluations=field_evals,
                confidence=loc_confidence,
            )
        )

    return locations


def _get_field_from_result(
    result: dict[str, Any] | None, identity: str, field_name: str
) -> Any:
    """Extract a specific field value from an ExtractionResult dict by identity match."""
    if not result:
        return None
    records = result.get("records", [])
    for rec in records:
        if rec.get("identity_string", "") == identity:
            return rec.get("fields", {}).get(field_name)
    return None


def _determine_verdict(
    agent_value: Any, pipeline_value: Any, confidence: float, llm_verdict: str | None
) -> Verdict:
    """Determine the verdict for a field comparison."""
    if llm_verdict == "fabricated":
        return Verdict.FABRICATED
    if llm_verdict == "ambiguous":
        return Verdict.AMBIGUOUS
    if pipeline_value is None:
        return Verdict.MATCH
    if agent_value is None:
        return Verdict.AMBIGUOUS

    # Simple equality check
    if str(agent_value).strip().lower() == str(pipeline_value).strip().lower():
        return Verdict.MATCH

    # Numeric tolerance
    try:
        a, b = float(agent_value), float(pipeline_value)
        if abs(a - b) <= 1.0 or abs(a - b) <= abs(a) * 0.01:
            return Verdict.MATCH
    except (ValueError, TypeError):
        pass

    if confidence >= 0.8:
        return Verdict.MATCH
    elif confidence <= 0.3:
        return Verdict.MISMATCH
    else:
        return Verdict.AMBIGUOUS
