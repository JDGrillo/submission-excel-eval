"""Generic Excel extractor.

Scans each sheet for rectangular header+data blocks and emits records as
``{normalized_header: value}`` dicts. Header detection is heuristic and does
not rely on sheet names or fixed column orderings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

import openpyxl

MIN_HEADER_COLS = 2
LABEL_RX = re.compile(
    r"^\s*(total|portfolio|summary|grand total|count|note|notes?:|\*|---|"
    r"primary locations|sub-?locations|ancillary|main locations).*",
    re.IGNORECASE,
)


_ALIASES = {
    "loc id": "location id",
    "id": "location id",
    "location #": "location id",
    "insd #": "insured id",
    "structure name": "location name",
    "location": "location name",
    "address": "street address",
    "street": "street address",
    "st": "state",
    "zip": "zip code",
    "stories": "number of stories",
    "#": "number of stories",
    "sq ft": "square footage",
    "sq.ft.": "square footage",
    "sqft": "square footage",
    "bldg": "building value",
    "bldg value": "building value",
    "building": "building value",
    "contents": "contents value",
    "contents / mach & equip": "machinery eq",
    "contents/mach & equip": "machinery eq",
    "equip": "equipment value",
    "eqpt & bins": "equipment value",
    "avg stock selling price stp ded 30m per location": "stock",
    "avg stock": "stock",
    "100% business income 2026": "bi value",
    "100% business income": "bi value",
    "bi": "bi value",
    "2026 total": "tiv",
    "total": "tiv",
    "total rp value": "building value",
    "total pp value": "machinery eq",
    "occ type": "occupancy",
    "location occupancy": "occupancy",
    "occupancy code  atc": "occupancy code",
    "const. code. atc": "construction",
    "const code  atc": "construction",
    "age": "year built",
    "owned / leased": "ownership",
    "owned/leased": "ownership",
    "spklr": "sprinklers",
    "fp class": "fire class",
    "sprink": "sprinklers",
    "fd dist": "dist to fd mi",
    "dist coast": "coast dist mi",
    "dist fault": "fault dist mi",
    "elev": "elevation ft",
    "precip": "annual precip in",
    "%_as": "pct admitted",
    "/sq ft": "value per sqft",
}


def _norm_header(s: Any) -> str:
    if s is None:
        return ""
    t = str(s).strip().lower()
    t = re.sub(r"[\(\)\[\]\?\*\.,;:$]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return _ALIASES.get(t, t)


def _norm_header_raw(s: Any) -> str:
    """Like `_norm_header` but skips alias substitution.

    Used to distinguish duplicate normalized headers caused by genuine
    repetition (stacked sub-table) vs. alias collisions (a single wide
    table with semantically overlapping columns).
    """
    if s is None:
        return ""
    t = str(s).strip().lower()
    t = re.sub(r"[\(\)\[\]\?\*\.,;:$]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _looks_like_label(row: list[Any]) -> bool:
    populated = [c for c in row if c not in (None, "")]
    if not populated:
        return False
    text_cells = [c for c in populated if isinstance(c, str)]
    # Single text cell => heading/note
    if len(populated) == 1 and text_cells:
        return True
    if text_cells and LABEL_RX.match(text_cells[0]):
        return True
    # "Label: value" summary row
    if text_cells and text_cells[0].rstrip().endswith(":") and len(populated) <= 2:
        return True
    # Sparse banner row spread across many columns with no adjacent text run
    # that could itself be a header.
    if (
        len(row) >= 6
        and len(populated) <= max(3, len(row) // 6)
        and len(text_cells) == len(populated)
        and not _has_adjacent_text_run(row)
    ):
        return True
    return False


def _has_adjacent_text_run(row: list[Any], min_run: int = 2) -> bool:
    """True if `row` contains a run of `>= min_run` adjacent non-empty strings."""
    run = 0
    for v in row:
        if isinstance(v, str) and v.strip():
            run += 1
            if run >= min_run:
                return True
        else:
            run = 0
    return False


_SUBTOTAL_RX = re.compile(
    r"^\s*(grand\s+)?(sub-?)?total\b|\btotal\s*$|\bsubtotal\b", re.IGNORECASE
)


def _is_subtotal_row(slice_: list[Any]) -> bool:
    """Detect a rollup/subtotal row interleaved between detail rows.

    Exactly one text cell matching Total/Subtotal keywords plus one or more
    numeric cells. Detail rows always have multiple text cells, so a
    single-text row with totals reliably indicates a rollup.
    """
    populated = [v for v in slice_ if v not in (None, "")]
    if len(populated) < 2:
        return False
    text_cells = [v for v in populated if isinstance(v, str) and v.strip()]
    if len(text_cells) != 1:
        return False
    numeric_cells = [
        v
        for v in populated
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    if not numeric_cells:
        return False
    return bool(_SUBTOTAL_RX.search(text_cells[0]))


def _detect_header(row: list[Any], start_col: int = 0) -> tuple[int, int] | None:
    """Find a run of >=MIN_HEADER_COLS adjacent string cells. Returns (start, end_exclusive) or None."""
    n = len(row)
    i = start_col
    while i < n:
        if isinstance(row[i], str) and row[i].strip():
            j = i
            while j < n and isinstance(row[j], str) and row[j].strip():
                j += 1
            if j - i >= MIN_HEADER_COLS:
                return (i, j)
            i = j + 1
        else:
            i += 1
    return None


def _row_is_blank_or_label(row: list[Any], c_start: int, c_end: int) -> bool:
    """True if row[c_start:c_end] is blank or is a label/heading row."""
    slice_ = row[c_start:c_end] if row else []
    if not any(v not in (None, "") for v in slice_):
        return True
    return _looks_like_label(list(slice_))


def _row_looks_like_header(row: list[Any], c_start: int, c_end: int) -> bool:
    """True if the slice looks like a header row.

    All cells must be strings. We don't aggressively cap cell length: some
    SOVs use long descriptive questionnaire-style headers. Data rows are
    excluded by the all-strings check (they almost always interleave
    ints/floats/dates). A minority of cells may be year/year-range labels
    like ``2026`` or ``2025-2026`` -- common as column headers on SOVs.
    """
    slice_ = row[c_start:c_end] if row else []
    populated = [v for v in slice_ if v not in (None, "")]
    if len(populated) < MIN_HEADER_COLS:
        return False
    numeric_cells = 0
    for v in populated:
        if not isinstance(v, str):
            return False
        if len(v) > 400:  # multi-paragraph blob, not a header
            return False
        stripped = v.strip().replace(".", "").replace("-", "").replace(",", "")
        if stripped.isdigit():
            # Tolerate cells that look like a year or year-range tag
            # (e.g. '2026', '2025-2026') -- common SOV column headers.
            if _looks_like_year_tag(v):
                numeric_cells += 1
                continue
            return False
    # If the majority of cells are purely numeric (even year-like), this
    # isn't a header row -- it's data masquerading as text.
    if numeric_cells * 2 > len(populated):
        return False
    return True


def _looks_like_year_tag(s: str) -> bool:
    """True for '2026', '2025-2026', '25/26', etc."""
    parts = re.split(r"[-/\s]+", s.strip())
    parts = [p for p in parts if p]
    if not parts:
        return False
    for p in parts:
        if not p.isdigit():
            return False
        n = int(p)
        if not ((1900 <= n <= 2100) or (0 <= n <= 99)):
            return False
    return True


@dataclass
class Record:
    fields: dict[str, Any]
    source_sheet: str
    source_anchor: str  # e.g. "B7"

    def get(self, key: str, default: Any = None) -> Any:
        return self.fields.get(_norm_header(key), default)


@dataclass
class ExtractedWorkbook:
    records: list[Record] = field(default_factory=list)
    sheet_record_counts: dict[str, int] = field(default_factory=dict)
    skipped_rows: list[tuple[str, int, str]] = field(default_factory=list)


def _cell_anchor(col_idx: int, row_idx: int) -> str:
    """1-based row_idx, 0-based col_idx -> A1-style anchor."""
    letters = ""
    c = col_idx + 1
    while c:
        c, rem = divmod(c - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row_idx}"


def extract_workbook(path: str) -> ExtractedWorkbook:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = ExtractedWorkbook()

    for ws in wb.worksheets:
        # Single pass: capture cell values and rows that are (mostly)
        # strikethrough. Underwriters use strikethrough to mark locations
        # that should be ignored without deleting them. See struck-row rule
        # below.
        rows: list[list[Any]] = []
        struck_rows: set[int] = set()
        for r_idx, row_cells in enumerate(ws.iter_rows()):
            values: list[Any] = []
            populated_struck_flags: list[bool] = []
            for c in row_cells:
                v = c.value
                values.append(v)
                if v not in (None, ""):
                    populated_struck_flags.append(
                        bool(
                            getattr(c, "font", None) is not None
                            and getattr(c.font, "strike", False)
                        )
                    )
            rows.append(values)
            # Drop a row if >=80% of its populated cells are struck (with
            # at least 3 populated cells) -- tolerates a stray un-struck
            # cell -- or if all populated cells are struck.
            n_pop = len(populated_struck_flags)
            n_struck = sum(populated_struck_flags)
            if n_pop >= 3 and n_struck / n_pop >= 0.8:
                struck_rows.add(r_idx)
            elif n_pop > 0 and n_struck == n_pop:
                struck_rows.add(r_idx)
        if not rows:
            continue
        max_cols = max((len(r) for r in rows), default=0)
        rows = [r + [None] * (max_cols - len(r)) for r in rows]

        sheet_count = 0
        consumed: set[tuple[int, int, int]] = set()  # (row_idx, c_start, c_end)

        for r_idx, row in enumerate(rows):
            col_cursor = 0
            while True:
                hdr = _detect_header(row, start_col=col_cursor)
                if not hdr:
                    break
                c_start, c_end = hdr
                if (r_idx, c_start, c_end) in consumed:
                    col_cursor = c_end
                    continue

                # A real header is preceded by a blank/label row or sits at
                # the top of the sheet. Prevents all-string data rows
                # (contacts, names) from being mistaken for headers.
                if r_idx > 0 and not _row_is_blank_or_label(
                    rows[r_idx - 1], c_start, c_end
                ):
                    col_cursor = c_end
                    continue
                if not _row_looks_like_header(row, c_start, c_end):
                    col_cursor = c_end
                    continue

                # Require at least one populated cell directly under the header.
                if r_idx + 1 >= len(rows):
                    break
                next_row = rows[r_idx + 1]
                under = [next_row[c] for c in range(c_start, c_end)]
                if not any(v not in (None, "") for v in under):
                    col_cursor = c_end
                    continue

                headers = [str(row[c]).strip() for c in range(c_start, c_end)]
                norm = [_norm_header(h) for h in headers]
                # Duplicate normalized headers come from two cases:
                #   (a) side-by-side sub-tables with repeated column names
                #       -- split and process each sub-block.
                #   (b) raw headers are distinct but the alias map collapses
                #       them (e.g. 'Building Value' and 'Total RP Value'
                #       both -> `building value`). Keep the first occurrence
                #       and drop later duplicates so the wide record isn't
                #       fragmented.
                if len(set(norm)) != len(norm):
                    raw_norm = [_norm_header_raw(h) for h in headers]
                    raw_unique = len(set(filter(None, raw_norm))) == len(
                        [n for n in raw_norm if n]
                    )
                    if raw_unique:
                        # Case (b): suppress later duplicates.
                        seen_norm: set[str] = set()
                        for k, n in enumerate(norm):
                            if not n:
                                continue
                            if n in seen_norm:
                                norm[k] = ""
                            else:
                                seen_norm.add(n)
                    else:
                        # Case (a): split at first duplicate.
                        seen: set[str] = set()
                        split_at = None
                        for k, n in enumerate(norm):
                            if n in seen:
                                split_at = k
                                break
                            seen.add(n)
                        if split_at is not None and split_at >= MIN_HEADER_COLS:
                            c_end = c_start + split_at
                            headers = headers[:split_at]
                            norm = norm[:split_at]
                        else:
                            col_cursor = c_end
                            continue

                rr = r_idx + 1
                while rr < len(rows):
                    drow = rows[rr]
                    slice_ = drow[c_start:c_end]
                    populated = [v for v in slice_ if v not in (None, "")]
                    if not populated:
                        # Skip blank rows but stop if we hit a new header.
                        peek = rr + 1
                        while peek < len(rows) and not any(
                            v not in (None, "") for v in rows[peek][c_start:c_end]
                        ):
                            peek += 1
                        if peek >= len(rows):
                            break
                        if _row_looks_like_header(rows[peek], c_start, c_end):
                            break
                        rr = peek
                        continue
                    if _looks_like_label(list(slice_)):
                        out.skipped_rows.append((ws.title, rr + 1, str(slice_[:3])))
                        rr += 1
                        continue
                    if _is_subtotal_row(slice_):
                        out.skipped_rows.append(
                            (ws.title, rr + 1, str(slice_[:5]) + " [subtotal]")
                        )
                        rr += 1
                        continue
                    # Stacked sub-table sharing column structure: row looks
                    # like a fresh header whose first cell repeats the
                    # current block's first header.
                    if (
                        _row_looks_like_header(drow, c_start, c_end)
                        and isinstance(slice_[0], str)
                        and _norm_header(slice_[0]) == norm[0]
                    ):
                        break

                    if rr in struck_rows:
                        out.skipped_rows.append(
                            (ws.title, rr + 1, str(slice_[:5]) + " [strikethrough]")
                        )
                        rr += 1
                        continue

                    record_fields = {
                        norm[i]: slice_[i] for i in range(len(norm)) if norm[i]
                    }
                    rec = Record(
                        fields=record_fields,
                        source_sheet=ws.title,
                        source_anchor=_cell_anchor(c_start, rr + 1),
                    )
                    out.records.append(rec)
                    sheet_count += 1
                    rr += 1

                consumed.add((r_idx, c_start, c_end))
                col_cursor = c_end

        out.sheet_record_counts[ws.title] = sheet_count

    return out


def extract_flat(path: str) -> list[Record]:
    """Extract a single flat sheet. First non-empty row is the header."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    records: list[Record] = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        header_idx = None
        for i, r in enumerate(rows):
            if r and sum(1 for c in r if isinstance(c, str) and c.strip()) >= 3:
                header_idx = i
                break
        if header_idx is None:
            continue
        headers = [str(c).strip() if c is not None else "" for c in rows[header_idx]]
        norm = [_norm_header(h) for h in headers]
        for ri, r in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
            if not any(v not in (None, "") for v in r):
                continue
            fields_ = {norm[i]: r[i] for i in range(len(norm)) if norm[i]}
            records.append(
                Record(
                    fields=fields_,
                    source_sheet=ws.title,
                    source_anchor=_cell_anchor(0, ri),
                )
            )
        break  # output is single-sheet by contract
    return records


# Sentinels in SOV TIV columns meaning "already counted in the parent row".
_TIV_PLACEHOLDERS = {
    "included",
    "incl",
    "incl above",
    "incl below",
    "included above",
    "included below",
    "see above",
    "see below",
    "n/a",
    "na",
    "-",
    "tbd",
    "rolled up",
}

# Financial fields used as a fallback signal of "this group is a real
# location" when TIV itself is missing.
_TIV_FALLBACK_FIELDS = (
    "tiv",
    "building value",
    "machinery eq",
    "contents value",
    "equipment value",
    "stock",
    "bi value",
    "est replacement cost",
)


def _record_numeric_tiv(rec: Record) -> float | None:
    """Return a numeric TIV (or fallback total) for a record, else None.

    Order: curated fallback fields -> grounded fields (from output template)
    -> keyword sniff over record field names. Sniff matches must clear
    `_TIV_SNIFF_MIN` to filter out per-unit price noise.
    """
    for fld in _TIV_FALLBACK_FIELDS:
        n = _coerce_money(rec.fields.get(fld))
        if n is not None and n != 0:
            return n
    for fld in _GROUNDED_TIV_FIELDS:
        if fld in _TIV_FALLBACK_FIELDS:
            continue
        n = _coerce_money(rec.fields.get(fld))
        if n is not None and n != 0:
            return n
    for fname, v in rec.fields.items():
        if fname in _TIV_FALLBACK_FIELDS or fname in _GROUNDED_TIV_FIELDS:
            continue
        if not _field_name_is_tiv_like(fname):
            continue
        n = _coerce_money(v)
        if n is not None and abs(n) >= _TIV_SNIFF_MIN:
            return n
    return None


_TIV_KEYWORD_RX = re.compile(
    r"\btiv\b|\b(total|gross|grand)\s+(insured|insurance|value|values|tiv|limit)\b"
    r"|\binsured\s+value\b|\breplacement\s+cost\b|\btotal\s+value\b"
    r"|^\s*(grand\s+)?total\s*$|^\s*value(s)?\s*$"
    r"|\b(building|bldg|contents|stock|equipment|machinery|property)\s+value\b"
    r"|\b(building|bldg|contents|stock|equipment|machinery|property)\s+limit\b"
    r"|\blimit\s+of\s+(insurance|liability)\b",
    re.IGNORECASE,
)

# Minimum magnitude for a keyword-sniff TIV match. Filters noise like
# 'value per sqft' without affecting curated fields.
_TIV_SNIFF_MIN = 1000.0

# Extended by `prime_grounding_from_output_template`: normalized field
# names treated as TIV-equivalent / identity-bearing based on the output
# schema. Lets the extractor adopt the audit target's vocabulary without
# per-workbook alias edits.
_GROUNDED_TIV_FIELDS: set[str] = set()
_GROUNDED_IDENTITY_FIELDS: set[str] = set()


def prime_grounding_from_output_template(path: str | None) -> None:
    """Register the output workbook's header columns as TIV/identity hints.

    Lets the extractor recognize ambiguous input columns (e.g. a bare
    ``Value`` column) by matching them to the output schema. Safe to call
    multiple times or with ``None``.
    """
    if not path:
        return
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return
    try:
        ws = wb.worksheets[0]
        header_row = next(ws.iter_rows(values_only=True), ())
    finally:
        wb.close()
    for cell in header_row:
        if cell is None:
            continue
        n = _norm_header(cell)
        if not n:
            continue
        if _field_name_is_tiv_like(n) or n in _TIV_FALLBACK_FIELDS:
            _GROUNDED_TIV_FIELDS.add(n)
        if _field_name_is_identity_like(n):
            _GROUNDED_IDENTITY_FIELDS.add(n)


def _field_name_is_tiv_like(fname: str) -> bool:
    if not isinstance(fname, str):
        return False
    return bool(_TIV_KEYWORD_RX.search(fname))


def _coerce_money(v: Any) -> float | None:
    """Coerce a cell value to a float, honoring placeholder strings."""
    if v in (None, ""):
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s or _norm_value(s) in _TIV_PLACEHOLDERS:
        return None
    try:
        return float(s.replace(",", "").replace("$", "").replace("(", "-").replace(")", ""))
    except ValueError:
        return None


def _group_has_numeric_tiv(records: list[Record]) -> bool:
    return any(_record_numeric_tiv(r) is not None for r in records)


def _record_has_location_identity(rec: Record) -> bool:
    """True if record carries enough identity to represent a building/site.

    Identity = any field whose normalized name matches an address/location
    keyword and whose value is a non-empty string. Open-ended so new
    workbooks work without per-submission aliases. Output-grounded identity
    fields are also accepted.
    """
    for fname, v in rec.fields.items():
        if not (
            _field_name_is_identity_like(fname)
            or fname in _GROUNDED_IDENTITY_FIELDS
        ):
            continue
        if v in (None, ""):
            continue
        s = str(v).strip()
        if s:
            return True
    return False


_IDENTITY_KEYWORD_RX = re.compile(
    r"\b(address|street|city|town|municipality|county|parish|"
    r"site|premises|property\s+address|loc(ation)?\s+address)\b",
    re.IGNORECASE,
)


def _field_name_is_identity_like(fname: str) -> bool:
    if not isinstance(fname, str):
        return False
    return bool(_IDENTITY_KEYWORD_RX.search(fname))


def pick_building_source_sheets(records: Iterable[Record]) -> list[str]:
    """Pick the input sheet(s) most likely to carry the per-building roster.

    Scores each sheet by how many of its records combine a location
    identity with a numeric TIV (or fallback total). Returns the single
    top-scoring sheet (ties allowed). Year-aware: when several candidate
    sheets differ only by year (e.g. ``SOV 2026``/``SOV 2025``), older
    snapshots are dropped.
    """
    by_sheet: dict[str, list[Record]] = {}
    for r in records:
        by_sheet.setdefault(r.source_sheet, []).append(r)
    scores: dict[str, int] = {}
    for sheet, recs in by_sheet.items():
        scores[sheet] = sum(
            1
            for r in recs
            if _record_has_location_identity(r) and _record_numeric_tiv(r) is not None
        )
    scores = _drop_older_year_siblings(scores)
    best = max(scores.values(), default=0)
    if best == 0:
        return []
    # Prefer the single top-scoring sheet (ties allowed). Avoids pulling in
    # parallel roll-up sheets (premium allocations, mortgagee schedules)
    # that duplicate the building list with different money columns.
    return sorted(
        (s for s, n in scores.items() if n >= best),
        key=lambda s: -scores[s],
    )


_YEAR_RX = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")
# Trailing 2-digit year (e.g. ``SOV 14`` -> 2014). Only at end of name and
# preceded by a non-digit separator, to avoid false positives on names like
# ``P1&2`` or ``v3``.
_SHORT_YEAR_RX = re.compile(r"(?:^|[^\d])(\d{2})\s*$")


def _sheet_year_signature(name: str) -> tuple[str, int | None]:
    """(base_name, year) -- groups sibling sheets like ``SOV 2026``/``SOV 2025``."""
    m = _YEAR_RX.search(name)
    if m:
        year = int(m.group(0))
        base = (name[: m.start()] + name[m.end() :]).strip().lower()
        base = re.sub(r"\s+", " ", base).strip(" -_/")
        return base, year
    m2 = _SHORT_YEAR_RX.search(name)
    if m2:
        yy = int(m2.group(1))
        year = 2000 + yy if yy <= 30 else 1900 + yy
        base = name[: m2.start(1)].strip().lower()
        base = re.sub(r"\s+", " ", base).strip(" -_/")
        return base, year
    return name.strip().lower(), None


def _drop_older_year_siblings(scores: dict[str, int]) -> dict[str, int]:
    """Keep only sheets at the latest year. Unversioned sheets are left alone."""
    years = [
        _sheet_year_signature(name)[1] for name in scores.keys()
    ]
    years = [y for y in years if y is not None]
    if not years:
        return dict(scores)
    latest_year = max(years)
    out: dict[str, int] = {}
    for sheet, score in scores.items():
        _, year = _sheet_year_signature(sheet)
        if year is not None and year < latest_year:
            continue
        out[sheet] = score
    return out


def group_records_by_location(
    records: Iterable[Record],
) -> dict[str, list[Record]]:
    """Group extracted records by best-available location identifier.

    Two-pass strategy:
      * Records with address+city bucket by ``city|street_address``.
      * Records with only a soft name are absorbed into the addressed group
        when their name matches that group's city.
      * Records with only an id resolve to a name via a cross-walk.
    """
    records = list(records)

    id_to_name: dict[str, str] = {}
    for rec in records:
        name = rec.get("location name") or rec.get("structure name")
        loc_id = rec.get("location id")
        if name and loc_id:
            id_to_name[_norm_value(loc_id)] = _norm_value(name)

    def _record_key(rec: Record) -> str | None:
        name = rec.get("location name") or rec.get("structure name")
        loc_id = rec.get("location id")
        # Drop rollup pseudo-rows ("unscheduled", "non-owned", "portfolio",
        # "blanket") which can appear in either the name or id column.
        for label in (name, loc_id):
            if label and re.search(
                r"\b(unscheduled|non[\s-]?owned|portfolio|blanket)\b",
                str(label),
                re.IGNORECASE,
            ):
                return None
        addr = rec.get("street address") or rec.get("address")
        city = rec.get("city")
        if city and addr:
            na = _address_group_key(addr)
            if na:
                return f"{_norm_value(city)}|{na}"
            return _norm_value(city)
        if city:
            return _norm_value(city)
        if name:
            return _norm_value(name)
        if loc_id:
            idk = _norm_value(loc_id)
            return id_to_name.get(idk, idk)
        if addr:
            return _address_group_key(addr)
        return None

    initial: dict[str, list[Record]] = {}
    for rec in records:
        key = _record_key(rec)
        if not key:
            continue
        initial.setdefault(key, []).append(rec)

    # Build city -> set of addressed-group keys (keys containing a '|').
    addr_keys_by_city: dict[str, set[str]] = {}
    for key, recs in initial.items():
        if "|" not in key:
            continue
        city = key.split("|", 1)[0]
        addr_keys_by_city.setdefault(city, set()).add(key)

    # Parse `operations` text for parenthesized sub-location names so a
    # phrase like "Processing Plants (CityA & CityB)" at city=CityA yields
    # aliases {citya, cityb} -> citya.
    name_to_city: dict[str, str] = {}
    for rec in records:
        ops = rec.fields.get("operations")
        city = rec.fields.get("city")
        if not ops or not city:
            continue
        city_n = _norm_value(city)
        chunks: list[str] = []
        for paren in re.findall(r"\(([^)]+)\)", str(ops)):
            chunks.extend(re.split(r"\band\b|&|,|/", paren))
        for part in re.split(r",|/", str(ops)):
            bare = re.sub(r"\([^)]*\)", "", part).strip()
            chunks.append(bare)
        for chunk in chunks:
            alias = _norm_value(chunk)
            if alias and alias not in name_to_city:
                name_to_city[alias] = city_n
        name_to_city.setdefault(city_n, city_n)

    def _resolve_alias(name_key: str) -> str | None:
        """Map a soft location name to a city alias when possible."""
        if name_key in name_to_city:
            return name_to_city[name_key]
        # Embedded city: "field department <city>, <state>" contains a known city.
        for alias, city in name_to_city.items():
            if alias and len(alias) >= 4 and alias in name_key:
                return city
        # Token-prefix overlap (e.g. 'warehouse 5' -> 'warehouses').
        name_tokens = [t for t in re.split(r"\W+", name_key) if len(t) >= 4]
        for alias, city in name_to_city.items():
            alias_tokens = [t for t in re.split(r"\W+", alias) if t]
            for nt in name_tokens:
                for at in alias_tokens:
                    if at.startswith(nt) or nt.startswith(at):
                        return city
        # Acronym or letters-only prefix (e.g. 'abc' -> 'a b corp').
        if name_key.isalpha():
            for alias, city in name_to_city.items():
                initials = "".join(
                    t[0] for t in re.split(r"\W+", alias) if t
                )
                if initials and (initials == name_key or initials.startswith(name_key)):
                    return city
                letters_only = re.sub(r"\W+", "", alias)
                if len(name_key) >= 3 and letters_only.startswith(name_key):
                    return city
        return None

    # Absorb name-only groups into addressed groups by exact city match or
    # alias resolution (when exactly one addressed candidate exists).
    final: dict[str, list[Record]] = {}
    for key, recs in initial.items():
        if "|" not in key:
            target_city = (
                key if key in addr_keys_by_city else _resolve_alias(key)
            )
            if target_city:
                candidates = addr_keys_by_city.get(target_city, set())
                if len(candidates) == 1:
                    target = next(iter(candidates))
                    final.setdefault(target, []).extend(recs)
                    continue
        final.setdefault(key, []).extend(recs)

    # TIV-based validity check: SOV detail rows for buildings/occupancies
    # carry placeholders ('Included', 'incl above') because their values
    # are rolled into the parent row. A group with no numeric TIV (or
    # primary financial total) is almost certainly a sub-detail block or
    # equipment roster -- fold it into the only same-city TIV-bearing
    # group, if exactly one such target exists.
    valid_keys_by_city: dict[str, list[str]] = {}
    for key, recs in final.items():
        if "|" in key and _group_has_numeric_tiv(recs):
            city = key.split("|", 1)[0]
            valid_keys_by_city.setdefault(city, []).append(key)

    consolidated: dict[str, list[Record]] = {}
    for key, recs in final.items():
        if _group_has_numeric_tiv(recs):
            consolidated.setdefault(key, []).extend(recs)
            continue
        # Attach to a TIV-bearing same-city sibling if one exists.
        target_city: str | None = None
        if "|" in key:
            target_city = key.split("|", 1)[0]
        else:
            target_city = _resolve_alias(key)
        if target_city:
            candidates = valid_keys_by_city.get(target_city, [])
            if len(candidates) == 1:
                consolidated.setdefault(candidates[0], []).extend(recs)
                continue
        consolidated.setdefault(key, []).extend(recs)
    return consolidated


def _norm_value(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v).strip().lower())


_STREET_SUFFIX = {
    "street": "st",
    "str": "st",
    "st.": "st",
    "st": "st",
    "avenue": "ave",
    "av": "ave",
    "ave.": "ave",
    "ave": "ave",
    "road": "rd",
    "rd.": "rd",
    "rd": "rd",
    "boulevard": "blvd",
    "blvd.": "blvd",
    "blvd": "blvd",
    "highway": "hwy",
    "hwy.": "hwy",
    "hwy": "hwy",
    "parkway": "pkwy",
    "pkwy.": "pkwy",
    "pkwy": "pkwy",
    "drive": "dr",
    "dr.": "dr",
    "dr": "dr",
    "lane": "ln",
    "ln.": "ln",
    "court": "ct",
    "ct.": "ct",
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "n.": "n",
    "s.": "s",
    "e.": "e",
    "w.": "w",
}
_UNIT_RX = re.compile(
    r"(?:#|unit|ste|suite|apt|apartment|bldg|building)\s*[a-z0-9-]+",
    re.IGNORECASE,
)


def _norm_address(v: Any) -> str:
    """Normalize a street address so suffix variants ('St'/'Street'/'Str')
    and unit annotations ('#A104', 'Unit A104') collapse to the same key.
    """
    s = _norm_value(v)
    if not s:
        return ""
    s = _UNIT_RX.sub("", s)
    s = re.sub(r"[,;]", " ", s)
    # Dashes between non-digit characters split into spaces (e.g.
    # 'a-b12' -> 'a b12'). Numeric ranges like '610-638' are preserved.
    s = re.sub(r"(?<!\d)-|-(?!\d)", " ", s)
    # Split letter-digit and digit-letter transitions inside a token
    # (e.g. 'ab12' -> 'ab 12'); ordinal suffixes like '55th' are left alone
    # because short trailing letter runs aren't split off.
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)
    s = re.sub(r"(\d)([a-z]{3,})", r"\1 \2", s)
    s = re.sub(r"\s+", " ", s).strip()
    tokens = s.split()
    norm_tokens = [_STREET_SUFFIX.get(t, t.rstrip(".")) for t in tokens]
    return " ".join(norm_tokens).strip()


_SUFFIX_TOKENS = {
    "st", "ave", "rd", "blvd", "hwy", "pkwy", "dr", "ln", "ct", "way", "pl",
    "cir", "ter", "trail",
}


def _address_group_key(v: Any) -> str:
    """Group-key form of an address.

    Drops the trailing street-type suffix (so 'St' vs 'Ave' typos don't
    split a property in two), collapses a leading range to the leading
    number ('610-638 main st' -> '610 main'), and drops standalone
    numeric tokens that would prevent collapsing.
    """
    s = _norm_address(v)
    if not s:
        return ""
    tokens = [t for t in s.split() if t and not all(c in "-" for c in t)]
    if tokens and tokens[-1] in _SUFFIX_TOKENS:
        tokens = tokens[:-1]
    if tokens:
        first = re.split(r"[-/]", tokens[0])[0]
        if first.isdigit():
            tokens[0] = first
            # Drop adjacent numeric tokens from address ranges.
            while len(tokens) > 1 and tokens[1].isdigit():
                tokens.pop(1)
    return " ".join(tokens).strip()
