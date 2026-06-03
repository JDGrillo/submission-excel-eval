# Functional Requirements
## Version: 1.0.0

---

### REQ-F-001: Independent Document Extraction via Content Understanding
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent extracts structured data from source documents (Excel, PDF) using Foundry Content Understanding, independent of the existing pipeline.
- **Acceptance Criteria**:
  - [ ] AC-1: Excel SOV files produce per-location records with normalized field names
  - [ ] AC-2: PDF documents produce equivalent structured records
  - [ ] AC-3: Extraction handles multi-sheet workbooks with side-by-side and stacked layouts
  - [ ] AC-4: Results include source provenance (sheet name, cell reference or page number)
- **User Story**: As a QA Analyst, I want an independent extraction so that I can verify the pipeline's extraction is correct.
- **Dependencies**: []
- **Error Handling / Failure Modes**:
  - CU API unavailable → fail with clear error; do not fall back silently
  - Unsupported file format → reject with message listing supported formats
  - Partial extraction (some pages/sheets fail) → report partial results with warnings
- **Notes**: Content Understanding provides layout-aware extraction. Agent sends document bytes, receives structured JSON with field-value pairs and bounding boxes.

---

### REQ-F-002: Deterministic Extraction via Existing Extractor
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent invokes the existing `src/extractor.py` logic as a tool to produce a parallel extraction using proven heuristics.
- **Acceptance Criteria**:
  - [ ] AC-1: Produces identical output to running `src/extractor.py` standalone
  - [ ] AC-2: Exposed as a callable function tool in the agent
  - [ ] AC-3: Returns `ExtractedWorkbook` data structure (records + metadata)
- **User Story**: As a Pipeline Dev, I want the agent to use the same deterministic logic so discrepancies between methods highlight real issues.
- **Dependencies**: []
- **Error Handling / Failure Modes**:
  - Corrupted Excel file → openpyxl raises; tool returns structured error
  - No header blocks detected → return empty result with warning flag

---

### REQ-F-003: Extraction Reconciliation
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent merges results from CU extraction and deterministic extraction into a unified view, flagging disagreements.
- **Acceptance Criteria**:
  - [ ] AC-1: For each location, both extraction results are aligned by identity matching
  - [ ] AC-2: Field-level agreement/disagreement is recorded
  - [ ] AC-3: Where both agree, confidence is high; where they disagree, field is flagged for LLM judgment
  - [ ] AC-4: Numeric fields use tolerance matching (same as auditor: <1.0 abs or <1% relative)
- **User Story**: As a QA Analyst, I want to see where two extraction methods disagree so I know which fields need human review.
- **Dependencies**: [REQ-F-001, REQ-F-002]
- **Error Handling / Failure Modes**:
  - One extraction returns empty → proceed with single-source extraction, lower confidence scores

---

### REQ-F-004: Pipeline Output Ingestion
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent reads the existing pipeline's output workbook and audit reports to use as comparison baseline.
- **Acceptance Criteria**:
  - [ ] AC-1: Reads flat output Excel from `output/` directory
  - [ ] AC-2: Reads existing audit reports from `reports/` (JSON format)
  - [ ] AC-3: Normalizes pipeline output using same field normalization as agent's extractions
- **User Story**: As a QA Analyst, I want the agent to compare against what the pipeline produced so I get a second opinion.
- **Dependencies**: []
- **Error Handling / Failure Modes**:
  - No pipeline output available → agent evaluates extraction quality only (no cross-validation)

---

### REQ-F-005: Cross-Validation Against Pipeline Output
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent compares its own merged extraction against the pipeline's output, using the existing auditor logic plus LLM-powered semantic comparison.
- **Acceptance Criteria**:
  - [ ] AC-1: Location-count parity check (same as existing auditor)
  - [ ] AC-2: Per-field diff with fuzzy matching (rapidfuzz token_set_ratio ≥85)
  - [ ] AC-3: Missing/extra location detection
  - [ ] AC-4: Fabrication detection: fields in pipeline output not supported by any source document
  - [ ] AC-5: Agent explains *why* a diff exists (formatting variance vs. real error vs. ambiguity)
- **User Story**: As a QA Analyst, I want to know not just *what* differs but *why* it differs.
- **Dependencies**: [REQ-F-003, REQ-F-004]
- **Error Handling / Failure Modes**:
  - All locations unmatched → likely schema mismatch; report as structural error

---

### REQ-F-006: Semantic Judgment on Ambiguous Fields
- **Priority**: P1
- **Status**: Approved
- **Description**: For fields where extraction methods disagree or where the diff is ambiguous, the agent uses LLM reasoning to determine the correct value or flag as unresolvable.
- **Acceptance Criteria**:
  - [ ] AC-1: LLM receives: field name, source context (surrounding cells/text), both extracted values, pipeline value
  - [ ] AC-2: LLM returns: verdict (correct_value | ambiguous | fabricated), explanation, confidence
  - [ ] AC-3: LLM is NOT used for fields where deterministic methods agree (speed optimization)
  - [ ] AC-4: No cost constraints — LLM can be called liberally for ambiguous fields
- **User Story**: As an Underwriter, I want semantic judgment on ambiguous fields so I trust the final values.
- **Dependencies**: [REQ-F-003, REQ-F-005]
- **Error Handling / Failure Modes**:
  - LLM returns low-confidence answer → flag field as "needs human review"
  - LLM timeout/error → mark fields as "unresolved", continue with deterministic results

---

### REQ-F-007: Confidence Scoring
- **Priority**: P1
- **Status**: Approved
- **Description**: Each field and location receives a confidence score (0.0–1.0) based on extraction agreement, match quality, and LLM judgment.
- **Acceptance Criteria**:
  - [ ] AC-1: Score formula: `base = 1.0 if CU==deterministic==pipeline else 0.5 if 2-of-3 agree else 0.2`
  - [ ] AC-2: LLM judgment can boost or reduce score (±0.3 max)
  - [ ] AC-3: Location-level confidence = min(field confidences) for that location
  - [ ] AC-4: Run-level confidence = mean(location confidences)
- **User Story**: As a QA Analyst, I want confidence scores so I can prioritize which locations to manually verify.
- **Dependencies**: [REQ-F-005, REQ-F-006]
- **Error Handling / Failure Modes**:
  - Missing extraction source → cap confidence at 0.5 for affected fields

---

### REQ-F-008: Evaluation Report Generation
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent produces a structured evaluation report summarizing findings.
- **Acceptance Criteria**:
  - [ ] AC-1: JSON report with full machine-readable detail (per-field verdicts, scores, provenance)
  - [ ] AC-2: Markdown report with human-readable summary (location table, flagged issues, recommendations)
  - [ ] AC-3: Reports written to `reports/` directory with timestamped run folder
  - [ ] AC-4: Report includes: run metadata, overall score, per-location breakdown, flagged fields, fabrication alerts
- **User Story**: As a QA Analyst, I want a structured report I can review and share with underwriters.
- **Dependencies**: [REQ-F-005, REQ-F-006, REQ-F-007]
- **Error Handling / Failure Modes**:
  - Report generation fails → ensure partial results are still written (fail-safe)

---

### REQ-F-009: Entry Points (CLI, API, Interactive)
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent is invokable via three entry points: CLI, Python API, and interactive agent loop. CLI wraps API; agent can optionally interact in chat-style.
- **Acceptance Criteria**:
  - [ ] AC-1: CLI: `python -m agent.evaluate [input_docs...] [--pipeline-output path] [--report-dir path]`
  - [ ] AC-2: Python API: `from agent import evaluate; result = evaluate(input_paths, pipeline_output_path)`
  - [ ] AC-3: Interactive: Chat-style loop where user can ask follow-up questions about findings
  - [ ] AC-4: CLI auto-discovers input/output files from standard directories when not specified
  - [ ] AC-5: CLI exit code 0 = all confident, 1 = issues found
  - [ ] AC-6: Supports `--dry-run` to show what would be processed without calling APIs
- **User Story**: As a Pipeline Dev, I want CLI for scripts; as a QA Analyst, I want interactive mode to drill into findings.
- **Dependencies**: [REQ-F-008]
- **Error Handling / Failure Modes**:
  - Missing Azure credentials → clear error message with setup instructions

---

### REQ-F-010: Intra-Source Contradiction Detection
- **Priority**: P1
- **Status**: Approved
- **Description**: Agent detects contradictions within source documents (same location, different values across sheets/pages) and reports them with source provenance.
- **Acceptance Criteria**:
  - [ ] AC-1: Identity fields (name, address, city, state) flagged when multiple sheets disagree
  - [ ] AC-2: Numeric fields summed correctly across building rows; impossible sums flagged
  - [ ] AC-3: Contradiction report includes source sheet + cell reference for each conflicting value
- **User Story**: As a QA Analyst, I want to know when the source data itself is inconsistent.
- **Dependencies**: [REQ-F-003]
- **Error Handling / Failure Modes**:
  - Contradictions in identity fields → lower match confidence; do not auto-resolve

---

### REQ-F-011: PDF Source Document Support (All Types)
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent extracts data from ALL PDF source documents using Content Understanding. Expect zero consistency between PDFs — digitally-generated, scanned/OCR, freeform text, inconsistent layouts must all be handled.
- **Acceptance Criteria**:
  - [ ] AC-1: Digitally-generated PDFs: text + table extraction with layout preservation
  - [ ] AC-2: Scanned/OCR PDFs: full OCR via Content Understanding
  - [ ] AC-3: Freeform text PDFs: extract structured fields from unstructured narrative
  - [ ] AC-4: Inconsistent layouts: no assumption about document structure; CU must adapt per-document
  - [ ] AC-5: Extracted data normalized to same schema as Excel extraction
  - [ ] AC-6: Page number and bounding box included in provenance
  - [ ] AC-7: Graceful degradation: if CU cannot extract a field, mark as low-confidence rather than fail
- **User Story**: As a QA Analyst, I want ALL PDF types handled so I can validate submissions regardless of how the source was produced.
- **Dependencies**: [REQ-F-001]
- **Error Handling / Failure Modes**:
  - OCR confidence below threshold → flag affected fields as low-confidence
  - Layout detection failure → attempt extraction anyway; lower confidence on results
  - Completely unreadable pages → skip with warning; report partial results
  - CU severe limitations on a PDF type → surface as degraded extraction, don't fail silently
