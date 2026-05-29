# Submission Excel Evaluation

A standalone pipeline that audits the messy-Excel → flat-Excel extraction step
of the insurance submission process.

## Install

```pwsh
pip install -r requirements.txt
```

## Layout

```
input/    drop the messy multi-sheet workbook here   (e.g. input.xlsx)
output/   drop the flat single-sheet workbook here   (e.g. output.xlsx)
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

### Extract-only mode

To skip the comparison step and just produce the per-building extraction from
the input workbook (useful when there is no expected-output workbook yet, or
for inspecting what the extractor sees):

```pwsh
python -m src.evaluate --extract-only
```

This writes `extracted-input.xlsx` into a fresh `reports/run-<timestamp>/`
directory with two sheets:

- **Extracted Input** — one row per location that carries a numeric TIV.
- **No TIV** — sub-building / descriptive rows that have no monetary value
  of their own (typically rolled up into a parent row in the output).

It also prints per-sheet record counts and which sheet(s) the extractor
picked as the per-building roster. No output workbook is required, but if a
lone `output/*.xlsx` is present it will still be used to prime column-name
grounding. Override the destination with `--extracted-xlsx path\to\file.xlsx`
or the run directory with `--run-dir path\to\dir`.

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
