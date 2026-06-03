# Task Plan
## Version: 1.0.0
## PRD Version: 1.0.0
## Date: 2026-06-01
## Status: Draft

## Summary
- Total Tasks: 22
- DEV: 22
- P0: 14 | P1: 6 | P2: 2

## Execution Order

```mermaid
flowchart TD
    subgraph Phase 1: Foundation
        DEV-001[DEV-001: Scaffold]
        DEV-002[DEV-002: Config]
        DEV-003[DEV-003: Models]
        DEV-004[DEV-004: Dependencies]
    end

    subgraph Phase 2: Tools
        DEV-005[DEV-005: Det Extractor]
        DEV-006[DEV-006: CU Extractor]
        DEV-007[DEV-007: Pipeline Reader]
        DEV-008[DEV-008: Auditor Tool]
        DEV-009[DEV-009: Reconciler]
        DEV-010[DEV-010: Confidence]
    end

    subgraph Phase 3: Agent Core
        DEV-011[DEV-011: System Prompt]
        DEV-012[DEV-012: Judgment Prompt]
        DEV-013[DEV-013: Agent Def]
        DEV-014[DEV-014: Orchestration]
    end

    subgraph Phase 4: Entry Points
        DEV-015[DEV-015: Python API]
        DEV-016[DEV-016: CLI]
        DEV-017[DEV-017: Interactive]
    end

    subgraph Phase 5: Integration
        DEV-018[DEV-018: Reports]
        DEV-019[DEV-019: Contradictions]
        DEV-020[DEV-020: Error Handling]
        DEV-021[DEV-021: Logging]
        DEV-022[DEV-022: Dry-run]
    end

    DEV-001 --> DEV-002 & DEV-003 & DEV-004
    DEV-003 --> DEV-005 & DEV-006 & DEV-007 & DEV-008
    DEV-002 --> DEV-006
    DEV-005 & DEV-006 --> DEV-009
    DEV-009 --> DEV-010
    DEV-005 & DEV-006 & DEV-007 & DEV-008 --> DEV-013
    DEV-011 & DEV-012 --> DEV-013
    DEV-009 & DEV-010 & DEV-013 --> DEV-014
    DEV-014 --> DEV-015 & DEV-018
    DEV-015 --> DEV-016 & DEV-017
    DEV-014 --> DEV-019
    DEV-014 --> DEV-020 & DEV-021
    DEV-016 --> DEV-022
```

## Phase Plan

### Phase 1: Foundation
- Tasks: DEV-001, DEV-002, DEV-003, DEV-004
- Goal: Project structure, config, data models, dependencies in place
- Exit Criteria: `agent/` importable; models serialize/deserialize; config loads from env

### Phase 2: Tools
- Tasks: DEV-005, DEV-006, DEV-007, DEV-008, DEV-009, DEV-010
- Goal: All agent tools implemented and independently testable
- Exit Criteria: Each tool callable standalone with correct input/output contracts

### Phase 3: Agent Core
- Tasks: DEV-011, DEV-012, DEV-013, DEV-014
- Goal: Agent created via SDK, tools registered, orchestration loop functional
- Exit Criteria: Agent can run full extraction→compare→judge→score pipeline

### Phase 4: Entry Points
- Tasks: DEV-015, DEV-016, DEV-017
- Goal: All three invocation modes working
- Exit Criteria: CLI, Python API, and interactive loop all produce evaluation reports

### Phase 5: Integration & Polish
- Tasks: DEV-018, DEV-019, DEV-020, DEV-021, DEV-022
- Goal: Production-quality output, resilience, observability
- Exit Criteria: Reports generated; errors handled gracefully; structured logs emitted

## Task Index

| ID | Title | Phase | Priority | Size | Dependencies | REQs |
|----|-------|-------|----------|------|--------------|------|
| DEV-001 | Project scaffold | 1 | P0 | S | — | REQ-NF-011 |
| DEV-002 | Configuration module | 1 | P0 | S | DEV-001 | REQ-NF-003, REQ-NF-007 |
| DEV-003 | Pydantic data models | 1 | P0 | M | DEV-001 | REQ-F-003, REQ-F-007, REQ-F-008 |
| DEV-004 | Update dependencies | 1 | P0 | S | DEV-001 | REQ-NF-006 |
| DEV-005 | Deterministic extractor tool | 2 | P0 | M | DEV-003 | REQ-F-002, REQ-NF-010 |
| DEV-006 | Content Understanding extractor | 2 | P0 | L | DEV-002, DEV-003 | REQ-F-001, REQ-F-011, REQ-NF-002 |
| DEV-007 | Pipeline reader tool | 2 | P0 | S | DEV-003 | REQ-F-004, REQ-NF-011 |
| DEV-008 | Auditor tool | 2 | P0 | M | DEV-003 | REQ-F-005, REQ-NF-010 |
| DEV-009 | Reconciler | 2 | P0 | M | DEV-005, DEV-006 | REQ-F-003 |
| DEV-010 | Confidence scoring | 2 | P1 | S | DEV-009 | REQ-F-007 |
| DEV-011 | System prompt | 3 | P0 | S | — | REQ-F-006 |
| DEV-012 | Judgment prompt template | 3 | P1 | S | — | REQ-F-006 |
| DEV-013 | Agent definition + tool registration | 3 | P0 | M | DEV-005–008, DEV-011, DEV-012 | REQ-NF-001 |
| DEV-014 | Core evaluation orchestration | 3 | P0 | L | DEV-009, DEV-010, DEV-013 | REQ-F-005, REQ-F-006, REQ-NF-004, REQ-NF-005 |
| DEV-015 | Python API surface | 4 | P0 | S | DEV-014 | REQ-F-009 |
| DEV-016 | CLI entry point | 4 | P0 | M | DEV-015 | REQ-F-009, REQ-NF-011 |
| DEV-017 | Interactive agent loop | 4 | P1 | M | DEV-015 | REQ-F-009 |
| DEV-018 | Report generation | 5 | P0 | M | DEV-014 | REQ-F-008, REQ-NF-011 |
| DEV-019 | Intra-source contradiction detection | 5 | P1 | M | DEV-014 | REQ-F-010 |
| DEV-020 | Error handling + retry | 5 | P1 | M | DEV-014 | REQ-NF-008 |
| DEV-021 | Logging + tracing | 5 | P2 | S | DEV-014 | REQ-NF-009 |
| DEV-022 | Dry-run mode | 5 | P2 | S | DEV-016 | REQ-F-009 |

## Traceability Matrix

| REQ ID | DEV Tasks |
|--------|-----------|
| REQ-F-001 | DEV-006 |
| REQ-F-002 | DEV-005 |
| REQ-F-003 | DEV-003, DEV-009 |
| REQ-F-004 | DEV-007 |
| REQ-F-005 | DEV-008, DEV-014 |
| REQ-F-006 | DEV-011, DEV-012, DEV-014 |
| REQ-F-007 | DEV-003, DEV-010 |
| REQ-F-008 | DEV-003, DEV-018 |
| REQ-F-009 | DEV-015, DEV-016, DEV-017, DEV-022 |
| REQ-F-010 | DEV-019 |
| REQ-F-011 | DEV-006 |
| REQ-NF-001 | DEV-013 |
| REQ-NF-002 | DEV-006 |
| REQ-NF-003 | DEV-002 |
| REQ-NF-004 | DEV-014 |
| REQ-NF-005 | DEV-014 |
| REQ-NF-006 | DEV-004 |
| REQ-NF-007 | DEV-002 |
| REQ-NF-008 | DEV-020 |
| REQ-NF-009 | DEV-021 |
| REQ-NF-010 | DEV-005, DEV-006, DEV-007, DEV-008 |
| REQ-NF-011 | DEV-001, DEV-007, DEV-016, DEV-018 |
