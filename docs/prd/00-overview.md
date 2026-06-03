# PRD: Submission Evaluation Agent
## Version: 1.0.0
## Date: 2026-06-01
## Status: Approved

## 1. Executive Summary

An independent Evaluation Agent that performs second-opinion validation of insurance submission data processing. It ingests the same source documents (Excel SOVs, PDFs) and the existing pipeline's outputs, runs its own extraction and comparison, and produces a meta-evaluation with confidence scores and semantic quality judgments.

Built on **Microsoft Agent Framework** (`azure-ai-projects` SDK) with **Foundry Content Understanding** for document intelligence.

## 2. Business Context & Goals

| Goal | Metric |
|------|--------|
| Catch extraction errors the deterministic pipeline misses | Human review confirms flagged issues are real |
| Identify fabricated/hallucinated output fields | 100% flagging rate for fields absent from all source docs |
| Provide confidence-scored validation | Per-field confidence 0–1.0 |
| Reduce human QA review time | ≥50% reduction in manual spot-check hours |

**Problem**: The existing pipeline (`src/`) is deterministic and heuristic-based. It handles well-structured SOVs but can miss ambiguous layouts, merged cells, PDF-only data, or semantically equivalent but syntactically different field values. A second evaluator with LLM-powered semantic understanding catches what regex/heuristics miss.

## 3. Target Users / Personas

| Persona | Role | Needs |
|---------|------|-------|
| QA Analyst | Reviews pipeline output before client delivery | Confidence scores, flagged discrepancies, explanation of issues |
| Underwriter | Consumes final SOV data | Assurance that TIV values and location counts are correct |
| Pipeline Dev | Maintains `src/` code | Feedback on where the deterministic extractor fails |

## 4. Success Metrics

- **Issue Detection**: Agent finds real issues the pipeline missed, validated by human review
- **Coverage**: Processes 100% of document types — Excel + ALL PDF variants (digital, scanned/OCR, freeform, inconsistent layouts)
- **Latency**: Full evaluation completes in <60s for typical 50-location SOV
- **Actionability**: ≥80% of flagged issues are confirmed real by human reviewer

## 5. Scope

### 5.1 In Scope
- Agent-based meta-evaluation of Excel SOV extraction
- Independent extraction via Foundry Content Understanding (Excel + PDF)
- Cross-validation against existing pipeline outputs
- Semantic judgment on ambiguous fields (LLM)
- Confidence scoring per field and per location
- Structured evaluation report output (JSON, Markdown)
- Wrapping existing `src/` modules as agent tools

### 5.2 Out of Scope
- Replacing the existing pipeline (this is additive)
- Real-time/streaming evaluation
- Multi-tenant deployment or auth
- Training/fine-tuning models
- UI/frontend

### 5.3 Future Considerations
- Human-in-the-loop feedback to improve agent prompts
- Batch evaluation across submission portfolios
- Integration with downstream underwriting systems

## 6. Dependencies & Integrations

| Dependency | Type | Notes |
|-----------|------|-------|
| Azure AI Foundry project | Infrastructure | Hosts agent, model deployments |
| Foundry Content Understanding | Service | Document extraction (Excel, PDF) |
| GPT-4o (or equivalent) | Model | Semantic judgment, ambiguity resolution |
| Existing `src/` pipeline | Internal | Provides deterministic tools + comparison baseline |
| Azure Blob Storage | Optional | Document staging for Content Understanding |

## 7. Resolved Questions

| # | Question | Decision |
|---|----------|----------|
| 1 | Which GPT model version/deployment for the agent? | **RESOLVED**: GPT-4o default, configurable via `AZURE_OPENAI_MODEL` env var. No hardcoding. |
| 2 | Should PDF extraction use Content Understanding alone or also invoke existing extractor as fallback? | **RESOLVED**: CU primary for all document types. Deterministic extractor for Excel only (it can't handle PDF). If CU has severe limitations, adapt — but start with CU. |
| 3 | Is there a ground-truth labeled dataset for accuracy measurement? | **RESOLVED**: No labeled dataset. Agent flags disagreements only. Success = "did it find real issues?" evaluated by human review. No accuracy metrics claimed. |
| 4 | Rate limits / cost budget for per-field LLM calls? | **RESOLVED**: No cost constraints. LLM can be called liberally. Still skip when deterministic methods agree (for speed, not cost). |
| 5 | Should agent persist state between runs or be stateless? | **RESOLVED**: Stateless. Local Python agent, runs on-demand. |
