# Architecture Overview
## Version: 1.0.0

## 1. System Context Diagram

```mermaid
graph TB
    subgraph Sources
        EXCEL[Excel SOV Files]
        PDF[PDF Documents]
    end

    subgraph Existing Pipeline
        EXT[src/extractor.py]
        AUD[src/auditor.py]
        EVAL[src/evaluate.py]
        PIPE_OUT[Pipeline Output<br/>reports/ + output/]
    end

    subgraph Evaluation Agent
        AGENT[Agent Orchestrator<br/>Microsoft Agent Framework]
        CU[Content Understanding<br/>Tool]
        DET_EXT[Deterministic Extractor<br/>Tool]
        DET_AUD[Deterministic Auditor<br/>Tool]
        LLM[LLM Reasoning<br/>Semantic Judgment]
    end

    EXCEL --> EXT
    PDF --> EXT
    EXT --> AUD --> EVAL --> PIPE_OUT

    EXCEL --> AGENT
    PDF --> AGENT
    PIPE_OUT --> AGENT

    AGENT --> CU
    AGENT --> DET_EXT
    AGENT --> DET_AUD
    AGENT --> LLM

    AGENT --> REPORT[Evaluation Report]
```

## 2. Component Architecture

```mermaid
graph LR
    subgraph Agent Runtime
        direction TB
        ORCH[Agent Orchestrator]
        ORCH --> TOOLS[Tool Registry]
        TOOLS --> T1[extract_with_cu]
        TOOLS --> T2[extract_deterministic]
        TOOLS --> T3[compare_locations]
        TOOLS --> T4[validate_field]
        TOOLS --> T5[read_pipeline_output]
        TOOLS --> T6[compute_confidence]
    end

    subgraph External Services
        FOUNDRY[Azure AI Foundry]
        CU_SVC[Content Understanding API]
        MODEL[GPT-4o Deployment]
    end

    ORCH --> MODEL
    T1 --> CU_SVC
    ORCH --> FOUNDRY
```

**Single agent with multiple tools** — not multi-agent. Rationale:
- The workflow is sequential (extract → compare → judge → report)
- No parallelism benefit from splitting into sub-agents
- Tool dispatch gives the LLM flexibility to re-invoke tools based on intermediate findings

## 3. Data Flow

```mermaid
sequenceDiagram
    participant User
    participant Agent
    participant CU as Content Understanding
    participant DetExt as Deterministic Extractor
    participant DetAud as Deterministic Auditor
    participant LLM as GPT-4o

    User->>Agent: evaluate(input_docs, pipeline_output)
    
    Agent->>CU: Extract fields from source docs
    CU-->>Agent: Structured extraction (CU)
    
    Agent->>DetExt: Extract fields from source docs
    DetExt-->>Agent: Structured extraction (deterministic)
    
    Agent->>Agent: Merge/reconcile dual extractions
    
    Agent->>DetAud: Compare merged extraction vs pipeline output
    DetAud-->>Agent: Field diffs, missing/extra locations
    
    Agent->>LLM: Judge ambiguous diffs, score confidence
    LLM-->>Agent: Semantic verdicts + confidence scores
    
    Agent-->>User: Evaluation Report (JSON/MD)
```

## 4. Data Model

| Entity | Key Fields | Relationships |
|--------|-----------|---------------|
| EvaluationRun | run_id, timestamp, input_paths[], output_path | Has many LocationEvaluation |
| LocationEvaluation | location_key, identity_string, match_score | Belongs to EvaluationRun, has many FieldEvaluation |
| FieldEvaluation | field_name, source_value, pipeline_value, agent_value, confidence, verdict | Belongs to LocationEvaluation |
| ExtractionResult | source, method (CU\|deterministic), records[] | Referenced by LocationEvaluation |
| Verdict | category (match\|mismatch\|ambiguous\|fabricated), explanation | Embedded in FieldEvaluation |

## 5. Technology Stack

| Layer | Technology | Rationale |
|-------|-----------|-----------|
| Agent Framework | `azure-ai-projects` (Microsoft Agent Framework) | Native Foundry integration, local function tool support |
| Hosting | Local Python process (v1) | On-demand CLI/API execution; interfaces designed for future hosted deployment |
| Document Intelligence | Foundry Content Understanding (preview) | Handles Excel + ALL PDF types (digital, scanned, OCR, freeform, inconsistent layouts) |
| LLM | GPT-4o via Azure AI Foundry (configurable via `AZURE_OPENAI_MODEL` env var) | Best quality for semantic judgment; model not hardcoded |
| Deterministic Extraction | `openpyxl` + existing `src/extractor.py` | Proven heuristics, zero LLM cost |
| Fuzzy Matching | `rapidfuzz` + existing `src/auditor.py` | Fast token_set_ratio for identity matching |
| Runtime | Python 3.11+ | Existing codebase compatibility |
| Auth | `azure-identity` (DefaultAzureCredential) | Standard Azure auth chain |

## 6. Key Design Decisions

| ID | Decision | Rationale | Status |
|----|----------|-----------|--------|
| ADD-001 | Single agent, not multi-agent | Sequential workflow; tool dispatch sufficient | Accepted |
| ADD-002 | Dual extraction (CU + deterministic) then merge | CU handles PDF/complex layouts; deterministic is fast/free for well-structured Excel | Accepted |
| ADD-003 | LLM judges diffs, does NOT do primary extraction | Avoids hallucination in numeric fields; LLM only resolves ambiguity | Accepted |
| ADD-004 | Existing `src/` wrapped as function tools, not rewritten | Preserve proven logic; agent orchestrates when to call each | Accepted |
| ADD-005 | Confidence scores are computed, not LLM-generated | Deterministic formula based on extraction agreement + match quality | Accepted |
| ADD-006 | Agent uses local function tools (not code interpreter) | Deterministic tools need direct Python access, not sandboxed exec | Accepted |
| ADD-007 | Local Python agent for v1 | `azure-ai-projects` SDK with local function tools. Interfaces designed for future hosted deployment (no filesystem coupling in tool contracts). | Accepted |
| ADD-008 | Foundry Content Understanding for all document extraction | Handles Excel + ALL PDF types (digital, scanned/OCR, freeform, inconsistent layouts). Accept preview status. | Accepted |
| ADD-009 | GPT-4o default, model configurable via env var | `AZURE_OPENAI_MODEL` env var; no hardcoded model name | Accepted |
| ADD-010 | Three entry points: CLI, Python API, interactive agent loop | CLI wraps API; agent can optionally interact in chat-style loop | Accepted |
| ADD-011 | No cost constraints; LLM skipped for speed not budget | Skip LLM when deterministic methods agree (performance optimization, not cost) | Accepted |

## 7. Security Architecture

- **Auth**: `DefaultAzureCredential` → Foundry project; no secrets in code
- **Data**: Documents processed in-memory; no persistence beyond report output
- **Network**: Agent calls Azure AI services over HTTPS; no inbound endpoints
- **PII**: Location addresses treated as business data, not PII; no redaction needed
- **Input validation**: File paths validated against allowed directories (`input/`, `output/`)

## 8. Observability Architecture

- **Logging**: Python `logging` module; structured JSON logs at INFO/DEBUG levels
- **Tracing**: Azure AI Foundry built-in tracing for agent runs (tool calls, token usage)
- **Metrics**: Per-run: extraction time, tool invocations, token count, confidence distribution
- **Health**: Agent is invoked on-demand (CLI); no long-running service to health-check

## 9. Infrastructure Requirements (Non-Implementation)

| Resource | Spec |
|----------|------|
| Azure AI Foundry project | With GPT-4o deployment (model configurable via env var) |
| Content Understanding resource | Same region as Foundry project; preview status accepted |
| Python environment | 3.11+, dependencies in requirements.txt |
| Storage | Local filesystem (input/, output/, reports/) |
| Compute | Local execution; no cloud compute beyond API calls |
| Entry points | CLI (`python -m agent.evaluate`), Python API (`from agent import evaluate`), interactive agent loop |
