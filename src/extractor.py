"""Generic Excel extractor.

Reads any xlsx workbook and yields tabular records by scanning each sheet for
rectangular blocks of data. Header detection is heuristic and does NOT rely on
sheet names or a fixed column ordering.

Approach
--------
1. For every sheet, walk rows top-to-bottom.
2. A "header row" is a row where >= MIN_HEADER_COLS adjacent cells are non-empty
   strings, and the row immediately below has at least one numeric/string value
   under one of those header cells. Headers must be unique within the row.
3. Once a header is found, consume contiguous rows below it as records until we
   hit either (a) a fully blank row, (b) a row whose only populated cell looks
   like a label / total row (matches LABEL_RX), or (c) a new header row.
4. Multiple blocks per sheet are supported (side-by-side or stacked) -- after a
   block ends we continue scanning from the row after it; for side-by-side
   blocks we re-scan the same row range with a starting column past the previous
   block.
5. Records are emitted as {normalized_header: value} dicts, with a `_source`
   field recording sheet + cell anchor for traceability.

The extractor is intentionally permissive: anything that isn't clearly tabular
(titles, totals, side notes) is discarded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

import openpyxl

MIN_HEADER_COLS = 2  # minimum adjacent non-empty header cells to count as header
LABEL_RX = re.compile(
    r"^\s*(total|portfolio|summary|grand total|count|note|notes?:|\*|---|"
    r"primary locations|sub-?locations|ancillary|main locations).*",
    re.IGNORECASE,
)


_ALIASES = {
    "loc id": "location id",
    "id": "location id",
    "structure name": "location name",
    "location": "location name",
    "address": "street address",
    "st": "state",
    "zip": "zip code",
    "stories": "number of stories",
    "sq ft": "square footage",
    "bldg": "building value",
    "bldg value": "building value",
    "contents": "contents value",
    "equip": "equipment value",
    "bi": "bi value",
    "total": "tiv",
    "occ type": "occupancy",
    "fp class": "fire class",
    "sprink": "sprinklers",
    "fd dist": "dist to fd mi",
    "dist coast": "coast dist mi",
    "dist fault": "fault dist mi",
    "elev": "elevation ft",
    "precip": "annual precip in",
}


def _norm_header(s: Any) -> str:
    """Normalize a header string for fuzzy comparison."""
    if s is None:
        return ""
    t = str(s).strip().lower()
    t = re.sub(r"[\(\)\[\]\?\*\.,;:$]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return _ALIASES.get(t, t)


def _looks_like_label(row: list[Any]) -> bool:
    populated = [c for c in row if c not in (None, "")]
    if not populated:
        return False
    text_cells = [c for c in populated if isinstance(c, str)]
    # Single populated cell that is text => almost certainly a heading/note
    if len(populated) == 1 and text_cells:
        return True
    # Multi-cell row whose lead text matches our label patterns
    if text_cells and LABEL_RX.match(text_cells[0]):
        return True
    # "Label: value" style summary rows (e.g. 'States Covered: WA, OR, ...',
    # 'Primary Sites: 10') -- first text cell ends in ':' and there is at most
    # one other value.
    if text_cells and text_cells[0].rstrip().endswith(":") and len(populated) <= 2:
        return True
    return False


def _detect_header(row: list[Any], start_col: int = 0) -> tuple[int, int] | None:
    """Find a run of >=MIN_HEADER_COLS adjacent string cells in row.

    Returns (start_col_idx, end_col_idx_exclusive) or None.
    """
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
    """True if the slice looks like a header row (short strings, no pure numerics)."""
    slice_ = row[c_start:c_end] if row else []
    populated = [v for v in slice_ if v not in (None, "")]
    if len(populated) < MIN_HEADER_COLS:
        return False
    for v in populated:
        if not isinstance(v, str):
            return False
        if len(v) > 40:
            return False
        tokens = re.split(r"\s+", v.strip())
        if any(
            t.replace(".", "").replace("-", "").replace(",", "").isdigit()
            for t in tokens
            if t
        ):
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
        rows: list[list[Any]] = [list(r) for r in ws.iter_rows(values_only=True)]
        if not rows:
            continue
        max_cols = max((len(r) for r in rows), default=0)
        rows = [r + [None] * (max_cols - len(r)) for r in rows]

        sheet_count = 0
        consumed: set[tuple[int, int, int]] = set()  # (row_idx, c_start, c_end)

        for r_idx, row in enumerate(rows):
            # Try to detect one or more header blocks in this row
            col_cursor = 0
            while True:
                hdr = _detect_header(row, start_col=col_cursor)
                if not hdr:
                    break
                c_start, c_end = hdr
                if (r_idx, c_start, c_end) in consumed:
                    col_cursor = c_end
                    continue

                # Guard: a real header is preceded by a blank/label row, or is
                # at the top of the sheet. This prevents data rows that happen
                # to be all-string (contacts, names, etc.) from being mistaken
                # for new headers.
                if r_idx > 0 and not _row_is_blank_or_label(
                    rows[r_idx - 1], c_start, c_end
                ):
                    col_cursor = c_end
                    continue
                if not _row_looks_like_header(row, c_start, c_end):
                    col_cursor = c_end
                    continue

                # Verify next row actually has data under these columns
                if r_idx + 1 >= len(rows):
                    break
                next_row = rows[r_idx + 1]
                under = [next_row[c] for c in range(c_start, c_end)]
                if not any(v not in (None, "") for v in under):
                    col_cursor = c_end
                    continue

                headers = [str(row[c]).strip() for c in range(c_start, c_end)]
                norm = [_norm_header(h) for h in headers]
                # If duplicate headers (e.g. two side-by-side blocks share names),
                # split the run at the first repeat and process each sub-block.
                if len(set(norm)) != len(norm):
                    seen: set[str] = set()
                    split_at = None
                    for k, n in enumerate(norm):
                        if n in seen:
                            split_at = k
                            break
                        seen.add(n)
                    if split_at is not None and split_at >= MIN_HEADER_COLS:
                        # process first half now; second half on next outer pass
                        c_end = c_start + split_at
                        headers = headers[:split_at]
                        norm = norm[:split_at]
                    else:
                        col_cursor = c_end
                        continue

                # Consume data rows
                rr = r_idx + 1
                while rr < len(rows):
                    drow = rows[rr]
                    slice_ = drow[c_start:c_end]
                    populated = [v for v in slice_ if v not in (None, "")]
                    if not populated:
                        # blank row: peek next non-blank; stop if it looks like
                        # a new header in the same column range, else tolerate.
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
                    # Row looks like a NEW header (i.e. its first cell, when
                    # normalized, repeats the current block's first header --
                    # a stacked sub-table sharing column structure).
                    if (
                        _row_looks_like_header(drow, c_start, c_end)
                        and isinstance(slice_[0], str)
                        and _norm_header(slice_[0]) == norm[0]
                    ):
                        break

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
    """Extract a single flat sheet (the output format).

    Treats the first non-empty row as headers and everything below as records.
    """
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    records: list[Record] = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        # find header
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


def group_records_by_location(
    records: Iterable[Record],
) -> dict[str, list[Record]]:
    """Group extracted records by best-available location identifier.

    Strategy:
      1. Build a name<->id cross-walk from any record that has BOTH a
         normalized location name and a location id.
      2. For each record, key by name (preferred), else by id resolved via the
         cross-walk to a name, else by id alone, else by (address, city).
      3. Records without any identifier are dropped.
    """
    records = list(records)

    id_to_name: dict[str, str] = {}
    for rec in records:
        name = rec.get("location name") or rec.get("structure name")
        loc_id = rec.get("location id")
        if name and loc_id:
            id_to_name[_norm_value(loc_id)] = _norm_value(name)

    groups: dict[str, list[Record]] = {}
    for rec in records:
        name = rec.get("location name") or rec.get("structure name")
        loc_id = rec.get("location id")
        key: str | None = None
        if name:
            key = _norm_value(name)
        elif loc_id:
            idk = _norm_value(loc_id)
            key = id_to_name.get(idk, idk)
        else:
            addr = rec.get("street address") or rec.get("address")
            city = rec.get("city")
            if addr and city:
                key = f"{_norm_value(addr)}|{_norm_value(city)}"
        if not key:
            continue
        groups.setdefault(key, []).append(rec)
    return groups


def _norm_value(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v).strip().lower())
