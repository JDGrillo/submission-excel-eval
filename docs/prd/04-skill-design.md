# Skill & Tool Design
## Version: 1.0.0

## 1. Design Principle: Code vs. LLM

| Responsibility | Handled By | Rationale |
|---------------|-----------|-----------|
| Cell/row parsing, header detection | Deterministic code (extractor.py) | Regex + heuristics are reliable for structured data |
| Numeric comparison, tolerance checks | Deterministic code (auditor.py) | Math must be exact; LLMs hallucinate numbers |
| Fuzzy identity matching | Deterministic code (rapidfuzz) | Fast, reproducible, no token cost |
| Layout detection in PDFs | Content Understanding | Trained for document layout; better than heuristics |
| Complex Excel table detection | Content Understanding + existing heuristics | CU handles merged cells, images; heuristics handle well-structured sheets |
| Ambiguous field resolution | LLM | "Is '100% BI 2026' the same as 'Business Income'?" requires semantic understanding |
| Fabrication judgment | LLM | "Is this output field supported by any source?" requires reasoning over context |
| Quality narrative | LLM | Natural language explanation of findings |
| Confidence formula | Deterministic code | Must be reproducible and auditable |

## 2. Tool Registry

### Tool: `extract_deterministic`

```
Purpose: Run existing src/extractor.py logic on an Excel file
Source:  src/extractor.py → extract_workbook(), extract_flat()
Input:   { "file_path": str, "mode": "workbook" | "flat" }
Output:  { "records": [...], "sheet_record_counts": {...}, "source_sheets": [...] }
LLM use: None
```

**Mapping from existing code**:
- `extract_workbook(path)` → full multi-sheet extraction (for input SOVs)
- `extract_flat(path)` → single-sheet flat extraction (for output workbooks)
- `pick_building_source_sheets(records)` → sheet selection heuristic
- `group_records_by_location(records)` → identity-based grouping

### Tool: `extract_with_content_understanding`

```
Purpose: Extract structured data from Excel/PDF via Foundry Content Understanding
         Handles ALL PDF types: digital, scanned/OCR, freeform text, inconsistent layouts
Source:  New code (agent/tools/cu_extractor.py)
Input:   { "file_path": str, "doc_type": "excel" | "pdf" }
Output:  { "records": [...], "confidence_scores": {...}, "provenance": [...], "extraction_quality": "full" | "partial" | "degraded" }
LLM use: None (CU is a separate AI service, not the agent's LLM)
```

**Integration pattern**:
1. Upload document to Content Understanding (preview API)
2. Invoke custom analyzer (configured for SOV field schema)
3. Map CU field names → normalized names (same alias map as extractor.py)
4. Return structured records in same format as deterministic extractor
5. For degraded extractions (freeform/inconsistent PDFs), set `extraction_quality` flag

**PDF handling by type**:
- **Digital PDFs**: Direct text + table extraction with layout preservation
- **Scanned/OCR PDFs**: Full OCR pipeline; confidence scores per field
- **Freeform text PDFs**: Extract structured fields from unstructured narrative via CU's layout model
- **Inconsistent layouts**: No layout assumptions; CU adapts per-document; low-confidence fields flagged

**Graceful degradation**: If CU cannot extract a field type from a particular PDF, mark field as `extraction_quality: "degraded"` and lower confidence. Never fail silently.

### Tool: `compare_extractions`

```
Purpose: Run auditor comparison logic between two extraction results
Source:  src/auditor.py → compare()
Input:   { "input_extraction": {...}, "output_records": [...] }
Output:  { "report": AuditReport (serialized), "summary": {...} }
LLM use: None
```

**Mapping from existing code**:
- `compare(input_wb, output_records)` → full comparison
- `_consolidate_location(records)` → merge multi-row locations
- `_match_score(in_fields, out_fields)` → fuzzy identity matching
- `_field_values_equal(field_name, a, b)` → field-aware equality

### Tool: `read_pipeline_output`

```
Purpose: Load existing pipeline's output files (Excel + JSON audit report)
Source:  New wrapper around src/evaluate.py patterns
Input:   { "output_dir": str, "reports_dir": str }
Output:  { "output_records": [...], "audit_report": {...} | null }
LLM use: None
```

### Tool: `compute_confidence`

```
Purpose: Calculate per-field and per-location confidence scores
Source:  New code (agent/tools/confidence.py)
Input:   { "cu_value": any, "det_value": any, "pipeline_value": any, "llm_verdict": str | null }
Output:  { "score": float, "basis": str }
LLM use: None
```

**Formula** (deterministic):
```python
def compute_confidence(cu, det, pipeline, llm_verdict=None):
    sources = [cu, det, pipeline]
    non_null = [s for s in sources if s is not None]
    if len(non_null) == 0:
        return 0.0
    
    # Count agreements
    agreements = sum(1 for a, b in combinations(non_null, 2) if values_equal(a, b))
    max_agreements = len(non_null) * (len(non_null) - 1) / 2
    
    base = agreements / max_agreements if max_agreements > 0 else 0.5
    
    # LLM adjustment
    if llm_verdict == "confirmed":
        base = min(1.0, base + 0.3)
    elif llm_verdict == "fabricated":
        base = max(0.0, base - 0.3)
    
    return round(base, 2)
```

### Tool: `judge_ambiguous_fields`

```
Purpose: LLM resolves ambiguous field values that deterministic logic can't settle
Source:  New code (agent/tools/llm_judge.py) — BUT this is actually the agent's own LLM reasoning
Input:   (Presented as context in the agent's prompt, not a separate tool call)
Output:  Verdict per field embedded in agent response
LLM use: YES — this is the primary LLM value-add
```

**Note**: This is NOT a function tool. The agent's own reasoning handles this. The orchestrator presents ambiguous fields in the system/user prompt and the agent reasons about them directly. This avoids a tool-calling loop and uses the LLM's native judgment.

## 3. Agent System Prompt Design

```
You are an Evaluation Agent for insurance submission data.

Your job:
1. Extract data from source documents using your tools
2. Compare extractions against the existing pipeline's output
3. Judge ambiguous discrepancies using your reasoning
4. Produce a confidence-scored evaluation report

Rules:
- Trust deterministic tools for numeric values (never override a sum)
- Use your judgment ONLY for: semantic equivalence, ambiguous field names,
  fabrication detection, quality assessment
- When CU and deterministic extraction agree: confidence=1.0, skip judgment
- When they disagree: explain WHY and pick the more likely correct value
- Flag fabrications: fields in pipeline output not supported by any source

Output format: structured JSON with per-location, per-field verdicts.
```

## 4. Existing Code → Tool Mapping Summary

| Existing Module | Function(s) | Becomes | Changes Needed |
|----------------|-------------|---------|----------------|
| `src/extractor.py` | `extract_workbook()`, `extract_flat()` | `extract_deterministic` tool | Add JSON serialization of `ExtractedWorkbook`/`Record` |
| `src/extractor.py` | `_norm_header()`, `_ALIASES` | Shared utility (used by CU tool too) | Extract to `src/normalize.py` or keep in-place |
| `src/extractor.py` | `group_records_by_location()` | Internal to `extract_deterministic` tool | No change |
| `src/auditor.py` | `compare()` | `compare_extractions` tool | Add JSON serialization of `AuditReport` |
| `src/auditor.py` | `render_json()`, `render_markdown()` | Report generation (called by agent after evaluation) | No change |
| `src/auditor.py` | `_consolidate_location()` | Internal to `compare_extractions` tool | No change |
| `src/evaluate.py` | `_resolve_xlsx()`, file discovery | `read_pipeline_output` tool | Refactor into reusable utility |
| `src/evaluate.py` | `main()` | **Not a tool** — agent has its own entry points | New CLI/API/interactive in `agent/` |
| — (new) | — | `extract_with_content_understanding` tool | New: CU API integration (all PDF types) |
| — (new) | — | `compute_confidence` tool | New: confidence formula |

## 5. Directory Structure (Proposed)

```
submission-excel-evaluation/
├── src/                        # Existing (unchanged)
│   ├── __init__.py
│   ├── extractor.py
│   ├── auditor.py
│   └── evaluate.py
├── agent/                      # New: Evaluation Agent
│   ├── __init__.py             # Python API: `from agent import evaluate`
│   ├── __main__.py             # CLI: `python -m agent.evaluate`
│   ├── evaluate.py             # Core evaluation logic (API entry point)
│   ├── interactive.py          # Interactive chat-style agent loop
│   ├── agent_def.py            # Agent creation + tool registration
│   ├── config.py               # Env var configuration (AZURE_OPENAI_MODEL, etc.)
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── deterministic_extractor.py   # Wraps src/extractor.py
│   │   ├── cu_extractor.py              # Content Understanding integration (all PDF types)
│   │   ├── auditor_tool.py              # Wraps src/auditor.py
│   │   ├── pipeline_reader.py           # Reads existing pipeline output
│   │   └── confidence.py               # Confidence scoring
│   └── prompts/
│       └── system.md            # Agent system prompt
├── tests/
│   ├── fixtures/               # Sample SOV files for testing (Excel + all PDF types)
│   ├── test_tools.py           # Unit tests per tool
│   └── test_agent.py           # Integration test (mocked LLM)
├── docs/prd/                   # This PRD
├── input/
├── output/
├── reports/
└── requirements.txt            # Updated with azure-ai-projects, azure-identity, CU SDK
```

## 6. Entry Points

### CLI (`python -m agent.evaluate`)
- Wraps the Python API
- Argument parsing, file discovery, report writing
- Exit codes: 0 = confident, 1 = issues found

### Python API (`from agent import evaluate`)
- `evaluate(input_paths: list[Path], pipeline_output: Path | None) -> EvaluationResult`
- Clean interface, no filesystem side effects beyond report output
- Returns structured result object

### Interactive Agent Loop
- Chat-style interface for follow-up questions
- Agent retains thread context within a session
- User can ask "why is this field flagged?" or "show me the source for location X"

## 6. Function Tool Schema (azure-ai-projects format)

```python
# Example: how tools are registered with the agent
from azure.ai.projects.models import FunctionTool, ToolSet

tools = FunctionTool(functions=[
    {
        "name": "extract_deterministic",
        "description": "Extract structured records from an Excel file using deterministic heuristics",
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to the Excel file"},
                "mode": {"type": "string", "enum": ["workbook", "flat"], "description": "workbook=multi-sheet SOV, flat=single-sheet output"}
            },
            "required": ["file_path"]
        }
    },
    {
        "name": "extract_with_content_understanding",
        "description": "Extract structured records from Excel/PDF (all types: digital, scanned, freeform, inconsistent) using Foundry Content Understanding",
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to the document"},
                "doc_type": {"type": "string", "enum": ["excel", "pdf"], "description": "Document type. PDF handling covers all variants (digital, scanned/OCR, freeform, inconsistent layouts)."}
            },
            "required": ["file_path"]
        }
    },
    {
        "name": "compare_extractions",
        "description": "Compare extracted input records against output records, producing field-level diffs",
        "parameters": {
            "type": "object",
            "properties": {
                "input_records": {"type": "array", "description": "Records from source extraction"},
                "output_records": {"type": "array", "description": "Records from pipeline output"}
            },
            "required": ["input_records", "output_records"]
        }
    },
    {
        "name": "read_pipeline_output",
        "description": "Load the existing pipeline's output Excel and audit report",
        "parameters": {
            "type": "object",
            "properties": {
                "output_dir": {"type": "string", "default": "output/"},
                "reports_dir": {"type": "string", "default": "reports/"}
            }
        }
    },
    {
        "name": "compute_confidence",
        "description": "Calculate confidence score for a field given multiple extraction sources",
        "parameters": {
            "type": "object",
            "properties": {
                "cu_value": {"description": "Value from Content Understanding extraction"},
                "det_value": {"description": "Value from deterministic extraction"},
                "pipeline_value": {"description": "Value from existing pipeline output"},
                "llm_verdict": {"type": "string", "enum": ["confirmed", "fabricated", "ambiguous", null]}
            }
        }
    }
])
```
