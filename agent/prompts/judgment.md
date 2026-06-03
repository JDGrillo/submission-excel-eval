# Field Judgment Request

You are evaluating a specific field where extraction methods disagree. Analyze the evidence and provide a verdict.

## Field Under Review
- **Field Name**: {field_name}
- **Location**: {location_key}

## Extracted Values
| Source | Value |
|--------|-------|
| Content Understanding | {cu_value} |
| Deterministic Extractor | {det_value} |
| Pipeline Output | {pipeline_value} |

## Source Context
The following is the surrounding context from the source document where this field was extracted:
```
{source_context}
```

## Your Task
Determine which value (if any) is correct based on:
1. The source context above
2. Whether values are semantically equivalent despite different formatting
3. Whether any value appears fabricated (not supported by source)

## Required Response Format
Respond with EXACTLY this JSON structure:
```json
{
  "verdict": "correct_value | ambiguous | fabricated",
  "chosen_value": "<the correct value, or null if ambiguous/fabricated>",
  "explanation": "<brief explanation of your reasoning>",
  "confidence": <0.0 to 1.0>
}
```

### Verdict Definitions
- **correct_value**: One of the values is clearly correct; set `chosen_value` to it
- **ambiguous**: Multiple interpretations are valid; no single correct answer
- **fabricated**: The pipeline value is not supported by any source evidence
