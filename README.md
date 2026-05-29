# Submission Excel Evaluation

A standalone pipeline that audits the messy-Excel → flat-Excel extraction step
of the insurance submission process.

## Install

```pwsh
pip install -r requirements.txt
```

## Layout

```
input/    drop the messy multi-sheet workbook here   (e.g. locations-input.xlsx)
output/   drop the flat single-sheet workbook here   (e.g. locations-output.xlsx)
reports/  generated audit-report.md / audit-report.json
src/      pipeline code
```

## Run

With files in the default directories:

```pwsh
python -m src.evaluate
```

Or pass paths explicitly to override:

```pwsh
python -m src.evaluate path\to\input.xlsx path\to\output.xlsx --md custom.md --json custom.json
```

Exit code is non-zero when the audit finds any issue (suitable for CI).

## What it does

1. **Generic input extractor** (`src/extractor.py`) iterates every sheet in the
   input workbook and discovers tabular blocks heuristically — no reliance on
   sheet names or fixed column ordering. It handles side-by-side blocks,
   stacked sub-tables, summary rows, label rows, and inconsistent header
   wording (`Sprink?` ↔ `Sprinklers`, `Bldg $` ↔ `Building Value`, etc.).
2. **Flat output extractor** (`extract_flat`) reads the single-sheet output.
3. **Comparator** (`src/auditor.py`) groups input records per location (joined
   by name → id → address+city, with rapidfuzz fallback) and produces a
   per-location audit:
   - location count parity
   - locations missing from output / extras in output
   - field-level diffs (input value vs. output value, with source cell anchor)
   - fields that exist in input but were never carried to the output
   - fields that appear in output but weren't found in input
   - intra-input contradictions (same field, different values across sheets)
4. **Reports** in Markdown or JSON.

## Current findings on the bundled fixture

Running the pipeline on `locations-input.xlsx` → `locations-output.xlsx`
correctly identifies 22 input locations and 22 output rows (all matched). The
audit surfaces the real bugs in the current output:

- Contact-info columns (`Primary Contact`, `Phone`, `Email`, `Notes`) are
  positionally misaligned for many rows — the upstream process did a positional
  join against the `Contact Information` sheet without honoring its blank
  separator rows.
- Eight `Flood & Earthquake Data` and `Geographic Data` fields exist in the
  input but never made it to the output — confirm whether this is intentional.
