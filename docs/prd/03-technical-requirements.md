# Technical Requirements
## Version: 1.0.0

---

### REQ-NF-001: Azure AI Projects SDK Integration (Local Agent)
- **Category**: Infrastructure
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent uses `azure-ai-projects` SDK (Microsoft Agent Framework) with local function tools. Local Python process for v1; interfaces designed for future hosted deployment (no filesystem coupling in tool contracts).
- **Acceptance Criteria**:
  - [ ] AC-1: Agent created via `project_client.agents.create_agent()` with function tools
  - [ ] AC-2: Tools registered as `FunctionTool` definitions with JSON schema
  - [ ] AC-3: Agent run managed via threads + runs API
  - [ ] AC-4: Compatible with `azure-ai-projects>=1.0.0b*` (latest preview)
  - [ ] AC-5: Tool contracts use document bytes/URIs, not local filesystem paths (future-hosting ready)
- **Dependencies**: []

---

### REQ-NF-002: Foundry Content Understanding Integration
- **Category**: Infrastructure
- **Priority**: P0
- **Status**: Approved
- **Description**: Document extraction uses Foundry Content Understanding API (preview) for layout-aware extraction from Excel and ALL PDF types (digital, scanned/OCR, freeform, inconsistent layouts).
- **Acceptance Criteria**:
  - [ ] AC-1: Documents submitted via Content Understanding REST API or SDK
  - [ ] AC-2: Custom analyzer configured for SOV field extraction
  - [ ] AC-3: Handles documents up to 50MB (typical SOV size)
  - [ ] AC-4: Response includes field-value pairs with confidence scores and source coordinates
  - [ ] AC-5: Handles ALL PDF types: digitally-generated, scanned/OCR, freeform text, inconsistent layouts
  - [ ] AC-6: Graceful degradation when CU cannot fully extract a document type
- **Dependencies**: [REQ-NF-001]

---

### REQ-NF-003: Authentication & Authorization
- **Category**: Security
- **Priority**: P0
- **Status**: Approved
- **Description**: All Azure service calls use `DefaultAzureCredential` from `azure-identity`.
- **Acceptance Criteria**:
  - [ ] AC-1: Works with managed identity, CLI auth, and environment variables
  - [ ] AC-2: No secrets stored in code or config files
  - [ ] AC-3: Credential scope limited to required services (Foundry, Content Understanding)
- **Dependencies**: []

---

### REQ-NF-004: Performance - Extraction Latency
- **Category**: Performance
- **Priority**: P1
- **Status**: Approved
- **Description**: Full evaluation pipeline completes within acceptable time bounds.
- **Acceptance Criteria**:
  - [ ] AC-1: Deterministic extraction: <5s for 50-location SOV
  - [ ] AC-2: Content Understanding extraction: <30s for 50-location SOV
  - [ ] AC-3: LLM judgment calls: <20s total (batched)
  - [ ] AC-4: End-to-end: <60s for typical workload
- **Dependencies**: [REQ-F-001, REQ-F-002, REQ-F-006]

---

### REQ-NF-005: LLM Usage Strategy
- **Category**: Performance
- **Priority**: P2
- **Status**: Approved
- **Description**: LLM skipped when deterministic methods agree (speed optimization). No cost constraints.
- **Acceptance Criteria**:
  - [ ] AC-1: LLM not called when CU and deterministic extraction agree (speed, not cost)
  - [ ] AC-2: No per-evaluation cost ceiling — LLM can be called liberally
  - [ ] AC-3: Token usage logged per run for observability
- **Dependencies**: [REQ-F-006]

---

### REQ-NF-006: Python Dependencies
- **Category**: Infrastructure
- **Priority**: P0
- **Status**: Approved
- **Description**: Minimal dependency set extending existing requirements.
- **Acceptance Criteria**:
  - [ ] AC-1: Existing deps preserved: `openpyxl>=3.1`, `rapidfuzz>=3.6`
  - [ ] AC-2: New deps added: `azure-ai-projects>=1.0.0b5`, `azure-identity>=1.15`, Content Understanding SDK (preview)
  - [ ] AC-3: All deps pinned in `requirements.txt` with compatible ranges
  - [ ] AC-4: Python >=3.11 required
- **Dependencies**: []

---

### REQ-NF-007: Configuration Management
- **Category**: Infrastructure
- **Priority**: P0
- **Status**: Approved
- **Description**: Agent configuration via environment variables. Model name MUST be configurable, never hardcoded.
- **Acceptance Criteria**:
  - [ ] AC-1: Required env vars: `AZURE_AI_PROJECT_CONNECTION_STRING`, `AZURE_CONTENT_UNDERSTANDING_ENDPOINT`
  - [ ] AC-2: `AZURE_OPENAI_MODEL` env var for model name (default: `gpt-4o`)
  - [ ] AC-3: Optional `.env` file for local dev
  - [ ] AC-4: Match threshold, confidence formula weights configurable
  - [ ] AC-5: No model name hardcoded anywhere in source
- **Dependencies**: []

---

### REQ-NF-008: Error Handling & Resilience
- **Category**: Reliability
- **Priority**: P1
- **Status**: Approved
- **Description**: Agent handles transient failures gracefully.
- **Acceptance Criteria**:
  - [ ] AC-1: Azure API calls retry with exponential backoff (3 attempts)
  - [ ] AC-2: Partial failures produce partial reports (not total failure)
  - [ ] AC-3: All errors logged with context (document name, field, operation)
  - [ ] AC-4: Agent never silently swallows errors
- **Dependencies**: []

---

### REQ-NF-009: Logging & Tracing
- **Category**: Observability
- **Priority**: P2
- **Status**: Approved
- **Description**: Structured logging and Foundry tracing for debugging and audit.
- **Acceptance Criteria**:
  - [ ] AC-1: Python `logging` with JSON formatter at DEBUG/INFO/WARNING/ERROR levels
  - [ ] AC-2: Each tool invocation logged with input hash, duration, result summary
  - [ ] AC-3: Foundry agent tracing enabled (automatic with `azure-ai-projects`)
  - [ ] AC-4: Token usage tracked per LLM call
- **Dependencies**: [REQ-NF-001]

---

### REQ-NF-010: Testability
- **Category**: Reliability
- **Priority**: P1
- **Status**: Approved
- **Description**: Agent components are independently testable.
- **Acceptance Criteria**:
  - [ ] AC-1: Each tool function testable in isolation (no agent framework needed)
  - [ ] AC-2: Mock interfaces for Content Understanding and LLM calls
  - [ ] AC-3: Integration test with sample SOV files in `tests/fixtures/`
  - [ ] AC-4: CI-friendly: tests runnable without Azure credentials (mocked)
- **Dependencies**: []

---

### REQ-NF-011: File System Conventions
- **Category**: Infrastructure
- **Priority**: P2
- **Status**: Approved
- **Description**: Agent follows existing workspace conventions for I/O.
- **Acceptance Criteria**:
  - [ ] AC-1: Reads from `input/` and `output/` directories (same as existing pipeline)
  - [ ] AC-2: Writes reports to `reports/agent-run-<timestamp>/`
  - [ ] AC-3: No writes outside the workspace root
  - [ ] AC-4: Temp files cleaned up after run
- **Dependencies**: []
