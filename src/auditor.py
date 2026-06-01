"""Audit comparator.

Given an extracted input workbook (potentially many records per location
across many sheets) and an extracted output (one record per location),
produce an audit report covering location-count parity, missing locations,
per-field discrepancies (with fuzzy identity matching), output-only fields
(possible fabrications), and an input-coverage summary.

Matching uses rapidfuzz token_set_ratio on a composite identity string.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from .extractor import (
    ExtractedWorkbook,
    Record,
    _TIV_PLACEHOLDERS,
    _address_group_key,
    _group_has_numeric_tiv,
    _norm_address,
    _norm_header,
    _norm_value,
    _record_has_location_identity,
    group_records_by_location,
    pick_building_source_sheets,
)

MATCH_THRESHOLD = 85  # token_set_ratio threshold for input <-> output match

# Fields unique per location; differing values are real conflicts.
IDENTITY_FIELDS = {
    "location name",
    "street address",
    "city",
    "state",
    "zip code",
    "county",
}

# Numeric financial/area fields summed across multiple rows per property.
SUM_NUMERIC_FIELDS = {
    "building value",
    "machinery eq",
    "contents value",
    "equipment value",
    "stock",
    "bi value",
    "tiv",
    "square footage",
    "est replacement cost",
}

# All other fields are per-line-item attributes: distinct values are
# collected for display, never flagged as conflicts.


def _identity_string(rec_or_fields: Any) -> str:
    if isinstance(rec_or_fields, Record):
        f = rec_or_fields.fields
    else:
        f = rec_or_fields
    parts = [
        f.get("location name") or f.get("structure name") or "",
        f.get("street address") or f.get("address") or "",
        f.get("city") or "",
        f.get("state") or "",
    ]
    return " | ".join(_norm_value(p) for p in parts if p)


def _clean_value(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _is_blank(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and not v.strip():
        return True
    return False


def _norm_zip(v: Any) -> str:
    """Normalise a ZIP code to its 5-digit prefix."""
    if v is None:
        return ""
    s = str(v).strip()
    if "-" in s:
        s = s.split("-", 1)[0]
    digits = "".join(ch for ch in s if ch.isdigit())
    return digits[:5]


def _identity_equal(field_name: str, a: Any, b: Any) -> bool:
    """Identity-field equality aware of address/zip formatting variations."""
    if field_name in ("street address", "address"):
        return _norm_address(a) == _norm_address(b)
    if field_name == "zip code":
        return _norm_zip(a) == _norm_zip(b)
    return _norm_value(a) == _norm_value(b)


def _to_number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip().replace(",", "").replace("$", "")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _consolidate_location(records: list[Record]) -> dict[str, Any]:
    """Merge records (across sheets, or across building rows) for one location.

    Field semantics:
      * IDENTITY_FIELDS: keep first non-null; differing later values become
        conflicts.
      * SUM_NUMERIC_FIELDS: summed across all rows.
      * Other fields: distinct non-null values collected as a list (for
        display only, never flagged as a conflict).
    """
    merged: dict[str, Any] = {}
    conflicts: dict[str, list[tuple[str, Any]]] = {}
    provenance: dict[str, list[tuple[str, str]]] = {}
    sums: dict[str, float] = {}
    sum_counts: dict[str, int] = {}
    lists: dict[str, list[Any]] = {}
    list_seen: dict[str, set[str]] = {}

    for rec in records:
        for k, v in rec.fields.items():
            if _is_blank(v):
                continue
            v = _clean_value(v)
            provenance.setdefault(k, []).append((rec.source_sheet, rec.source_anchor))

            if k in SUM_NUMERIC_FIELDS:
                num = _to_number(v)
                if num is None:
                    # SOV placeholders ('Included', 'incl above') mean
                    # "already counted in the parent row".
                    if _norm_value(v) in _TIV_PLACEHOLDERS:
                        continue
                    # Non-numeric free text: surface as a list item.
                    seen = list_seen.setdefault(k, set())
                    nv = _norm_value(v)
                    if nv not in seen:
                        seen.add(nv)
                        lists.setdefault(k, []).append(v)
                    continue
                sums[k] = sums.get(k, 0.0) + num
                sum_counts[k] = sum_counts.get(k, 0) + 1
            elif k in IDENTITY_FIELDS:
                if k not in merged:
                    merged[k] = v
                elif not _identity_equal(k, merged[k], v):
                    bucket = conflicts.setdefault(
                        k, [(rec.source_sheet, merged[k])]
                    )
                    # De-dupe: same value across rows shows once per source sheet.
                    sig = (rec.source_sheet, _norm_value(v))
                    if sig not in {(s, _norm_value(x)) for s, x in bucket}:
                        bucket.append((rec.source_sheet, v))
            else:
                seen = list_seen.setdefault(k, set())
                nv = _norm_value(v)
                if nv not in seen:
                    seen.add(nv)
                    lists.setdefault(k, []).append(v)

    for k, total in sums.items():
        merged[k] = int(total) if total.is_integer() else total
    for k, vals in lists.items():
        # Numeric sum always wins over free-text in the same column,
        # otherwise a stray 'Included' string would mask a real total.
        if k in SUM_NUMERIC_FIELDS and k in sums:
            continue
        if len(vals) == 1:
            merged[k] = vals[0]
        else:
            merged[k] = vals
    return {
        "fields": merged,
        "conflicts": conflicts,
        "provenance": provenance,
        "sum_counts": sum_counts,
    }


# Backwards-compat alias (older code paths).
_consolidate_input_location = _consolidate_location


def _values_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    # Lists: compare as multisets of normalised values.
    if isinstance(a, list) or isinstance(b, list):
        la = a if isinstance(a, list) else [a]
        lb = b if isinstance(b, list) else [b]
        return sorted(_norm_value(x) for x in la) == sorted(
            _norm_value(x) for x in lb
        )
    # Numeric tolerance: <1.0 absolute or <1% relative (rollups + FX noise).
    na, nb = _to_number(a), _to_number(b)
    if na is not None and nb is not None:
        if abs(na - nb) < 1.0:
            return True
        if nb != 0 and abs(na - nb) / abs(nb) < 0.01:
            return True
        return False
    return _norm_value(a) == _norm_value(b)


def _field_values_equal(field_name: str, a: Any, b: Any) -> bool:
    """Field-aware diff: ZIP+4 vs 5-digit, address suffix variations, etc."""
    if field_name in ("street address", "address"):
        if not isinstance(a, list) and not isinstance(b, list):
            return _norm_address(a) == _norm_address(b)
    if field_name == "zip code":
        if not isinstance(a, list) and not isinstance(b, list):
            return _norm_zip(a) == _norm_zip(b)
    if field_name == "year built":
        ay = _project_years(a)
        by = _project_years(b)
        if ay is not None and by is not None:
            return ay == by
    if field_name == "number of stories":
        ax = _project_first_int(a)
        bx = _project_first_int(b)
        if ax is not None and bx is not None:
            return ax == bx
    return _values_equal(a, b)


_YEAR_RX = re.compile(r"(?:19|20)\d{2}")
_FIRST_INT_RX = re.compile(r"\d+")


def _project_years(v: Any) -> set[int] | None:
    """Project to a set of 4-digit years. Handles '1958-89', '1950s',
    '1965 w/ renovations through 1991' (=> {1965, 1991}).
    """
    items = v if isinstance(v, list) else [v]
    years: set[int] = set()
    for item in items:
        if _is_blank(item):
            continue
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            n = int(item)
            if 1800 <= n <= 2100:
                years.add(n)
                continue
        for full in _YEAR_RX.findall(str(item)):
            years.add(int(full))
    return years if years else None


def _project_first_int(v: Any) -> set[int] | None:
    """Project a scalar / list of number-of-stories values to leading ints."""
    items = v if isinstance(v, list) else [v]
    out: set[int] = set()
    for item in items:
        if _is_blank(item):
            continue
        if isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            out.add(int(item))
            continue
        m = _FIRST_INT_RX.search(str(item))
        if m:
            out.add(int(m.group(0)))
    return out if out else None


@dataclass
class LocationAudit:
    key: str
    identity: str
    matched: bool = False
    output_identity: str | None = None
    match_score: float | None = None
    field_diffs: list[dict[str, Any]] = field(default_factory=list)
    missing_in_output: list[str] = field(default_factory=list)
    extra_in_output: list[str] = field(default_factory=list)
    input_conflicts: dict[str, list] = field(default_factory=dict)
    # Full consolidated values for side-by-side rendering.
    input_fields: dict[str, Any] = field(default_factory=dict)
    output_fields: dict[str, Any] = field(default_factory=dict)
    input_provenance: dict[str, list] = field(default_factory=dict)


@dataclass
class AuditReport:
    input_location_count: int = 0
    input_valid_tiv_count: int = 0
    input_no_tiv_locations: list[str] = field(default_factory=list)
    input_source_sheets: list[str] = field(default_factory=list)
    output_location_count: int = 0
    matched_count: int = 0
    unmatched_input: list[str] = field(default_factory=list)
    unmatched_output: list[str] = field(default_factory=list)
    locations: list[LocationAudit] = field(default_factory=list)
    sheet_record_counts: dict[str, int] = field(default_factory=dict)
    input_fields_never_in_output: list[str] = field(default_factory=list)
    output_fields_never_in_input: list[str] = field(default_factory=list)
    portfolio_totals: dict[str, dict[str, float]] = field(default_factory=dict)
    # Per-location alternative input totals (e.g. machinery_eq + equipment_value)
    # that line up with the output.
    reconciliation_notes: list[dict[str, Any]] = field(default_factory=list)

    # --- Distinct-location comparison (per-site, not per-row) ---
    # Rows on each side are rolled up to a single physical site (city +
    # normalized street address). Lets us answer "do both files describe
    # the same number of distinct locations?" independent of how many
    # buildings each side splits a site into.
    input_distinct_location_count: int = 0
    output_distinct_location_count: int = 0
    distinct_locations_matched: int = 0
    distinct_locations_only_in_input: list[str] = field(default_factory=list)
    distinct_locations_only_in_output: list[str] = field(default_factory=list)


def _group_output_records(records: list[Record]) -> dict[str, list[Record]]:
    """Group output rows by (city|street_address) when possible."""
    groups: dict[str, list[Record]] = {}
    for rec in records:
        city = _norm_value(rec.get("city"))
        addr = _address_group_key(rec.get("street address"))
        name = _norm_value(rec.get("location name"))
        if city and addr:
            key = f"{city}|{addr}"
        elif city:
            key = city
        elif name:
            key = name
        elif addr:
            key = addr
        else:
            continue
        groups.setdefault(key, []).append(rec)
    return groups


def _match_score(in_fields: dict[str, Any], out_fields: dict[str, Any]) -> float:
    """Score (0..100) how strongly two consolidated locations are the same place.

    Combines exact matches on city+state and zip with fuzzy address/name
    similarity.
    """
    in_city = _norm_value(in_fields.get("city"))
    out_city = _norm_value(out_fields.get("city"))
    in_state = _norm_value(in_fields.get("state"))
    out_state = _norm_value(out_fields.get("state"))
    in_zip = _norm_value(in_fields.get("zip code"))[:5]
    out_zip = _norm_value(out_fields.get("zip code"))[:5]
    in_addr = _norm_address(
        in_fields.get("street address") or in_fields.get("address")
    )
    out_addr = _norm_address(out_fields.get("street address"))
    in_name = _norm_value(in_fields.get("location name"))
    out_name = _norm_value(out_fields.get("location name"))

    if in_addr and out_addr and in_addr == out_addr:
        return 100.0
    if in_zip and out_zip and in_zip == out_zip:
        if in_addr and out_addr:
            return max(95.0, float(fuzz.token_set_ratio(in_addr, out_addr)))
        return 95.0
    if in_city and out_city and in_city == out_city and in_state == out_state:
        if in_addr and out_addr:
            return max(90.0, float(fuzz.token_set_ratio(in_addr, out_addr)))
        return 90.0
    scores = [0.0]
    if in_addr and out_addr:
        scores.append(float(fuzz.token_set_ratio(in_addr, out_addr)))
    if in_name and out_name:
        scores.append(float(fuzz.token_set_ratio(in_name, out_name)))
    if in_name and out_city:
        scores.append(float(fuzz.token_set_ratio(in_name, out_city)))
    if in_city and out_name:
        scores.append(float(fuzz.token_set_ratio(in_city, out_name)))
    return max(scores)


def _row_match_score(
    in_fields: dict[str, Any], out_fields: dict[str, Any]
) -> float:
    """Score per-building rows. Addresses anchor; occupancy and dollar
    closeness disambiguate among multiple buildings at one site.
    """
    base = _match_score(in_fields, out_fields)
    if base < MATCH_THRESHOLD:
        return base
    in_occ = _norm_value(in_fields.get("occupancy"))
    out_occ = _norm_value(out_fields.get("occupancy"))
    in_bv = _to_number(in_fields.get("building value"))
    out_bv = _to_number(out_fields.get("building value"))
    # Weighted blend (address, occupancy, dollar amount). Missing terms are
    # dropped (and weight redistributed) so an input lacking, say, an
    # `occupancy` column doesn't lose points purely for the missing column.
    terms: list[tuple[float, float]] = [(0.5, base)]
    if in_occ and out_occ:
        terms.append((0.35, float(fuzz.token_set_ratio(in_occ, out_occ))))
    if in_bv is not None and out_bv is not None:
        denom = max(abs(in_bv), abs(out_bv), 1.0)
        rel_diff = abs(in_bv - out_bv) / denom
        terms.append((0.15, max(0.0, 100.0 - rel_diff * 100.0)))
    total_w = sum(w for w, _ in terms)
    return sum(w * s for w, s in terms) / total_w


def compare(input_wb: ExtractedWorkbook, output_records: list[Record]) -> AuditReport:
    report = AuditReport(sheet_record_counts=dict(input_wb.sheet_record_counts))

    # Group + consolidate input.
    grouped = group_records_by_location(input_wb.records)
    consolidated: dict[str, dict[str, Any]] = {
        k: _consolidate_location(v) for k, v in grouped.items()
    }
    report.input_location_count = len(consolidated)
    # A real location should have at least one row with a numeric TIV (or
    # equivalent financial total). Groups without are kept (they may be
    # valid equipment-only or non-owned sites) but called out separately.
    report.input_valid_tiv_count = sum(
        1 for recs in grouped.values() if _group_has_numeric_tiv(recs)
    )
    report.input_no_tiv_locations = sorted(
        _identity_string(consolidated[k]["fields"]) or k
        for k, recs in grouped.items()
        if not _group_has_numeric_tiv(recs)
    )

    # Per-building (per-row) audit. The output is a flat per-building
    # roster; the input typically has at least one parallel per-building
    # sheet (SOV, per-site summary, generic 'Locations' tab). We auto-detect
    # which sheet(s) carry the roster rather than hard-coding the name.
    src_sheets = set(pick_building_source_sheets(input_wb.records))
    report.input_source_sheets = sorted(src_sheets)
    in_rows: list[dict[str, Any]] = []
    for r in input_wb.records:
        if r.source_sheet not in src_sheets:
            continue
        if not _record_has_location_identity(r):
            continue
        in_rows.append(
            {
                "key": f"{r.source_sheet}!{r.source_anchor}",
                "fields": dict(r.fields),
                "provenance": {
                    f: [f"{r.source_sheet}!{r.source_anchor}"] for f in r.fields
                },
            }
        )

    out_rows: list[dict[str, Any]] = []
    for r in output_records:
        if not _record_has_location_identity(r):
            continue
        out_rows.append(
            {
                "key": f"{r.source_sheet}!{r.source_anchor}",
                "fields": dict(r.fields),
            }
        )

    report.output_location_count = len(out_rows)

    used_input_keys: set[str] = set()
    used_output_keys: set[str] = set()
    all_input_fields: set[str] = set()
    all_output_fields: set[str] = set()

    # Score every input/output row pair. Address must match (exact normalized,
    # zip-match, or fuzzy >=85); occupancy similarity then disambiguates among
    # multiple buildings at the same address. Building-value closeness is the
    # final tiebreaker so e.g. two 'Warehouse' rows at the same site match by
    # dollar amount.
    scores: list[tuple[float, str, str]] = []
    in_index = {e["key"]: e for e in in_rows}
    out_index = {e["key"]: e for e in out_rows}
    for ie in in_rows:
        for oe in out_rows:
            s = _row_match_score(ie["fields"], oe["fields"])
            if s >= MATCH_THRESHOLD:
                scores.append((s, ie["key"], oe["key"]))
    scores.sort(key=lambda t: -t[0])
    chosen_in_to_out: dict[str, tuple[str, float]] = {}
    chosen_out_to_in: dict[str, str] = {}
    for s, ik, ok in scores:
        if ik in chosen_in_to_out or ok in chosen_out_to_in:
            continue
        chosen_in_to_out[ik] = (ok, s)
        chosen_out_to_in[ok] = ik
        used_input_keys.add(ik)
        used_output_keys.add(ok)

    # Emit one LocationAudit per OUTPUT row (the canonical per-building list).
    for oe in out_rows:
        out_fields = oe["fields"]
        all_output_fields.update(out_fields.keys())
        identity = _identity_string(out_fields) or oe["key"]
        audit = LocationAudit(
            key=oe["key"],
            identity=identity,
            output_fields=dict(out_fields),
        )

        in_key = chosen_out_to_in.get(oe["key"])
        if in_key is None:
            report.unmatched_output.append(identity)
            report.locations.append(audit)
            continue

        ie = in_index[in_key]
        in_fields = ie["fields"]
        all_input_fields.update(in_fields.keys())
        audit.matched = True
        audit.match_score = chosen_in_to_out[in_key][1]
        audit.input_fields = dict(in_fields)
        audit.input_provenance = {k: list(v) for k, v in ie["provenance"].items()}
        audit.output_identity = _identity_string(in_fields) or in_key
        report.matched_count += 1

        for fld in sorted(set(in_fields) | set(out_fields)):
            in_val = in_fields.get(fld)
            out_val = out_fields.get(fld)
            if _is_blank(in_val) and _is_blank(out_val):
                continue
            if _is_blank(in_val):
                audit.extra_in_output.append(fld)
                continue
            if _is_blank(out_val):
                audit.missing_in_output.append(fld)
                continue
            if not _field_values_equal(fld, in_val, out_val):
                audit.field_diffs.append(
                    {
                        "field": fld,
                        "input_value": in_val,
                        "output_value": out_val,
                        "input_sources": audit.input_provenance.get(fld, []),
                    }
                )

        report.locations.append(audit)

    # Unmatched input rows (input buildings with no output counterpart).
    for ie in in_rows:
        if ie["key"] in used_input_keys:
            continue
        all_input_fields.update(ie["fields"].keys())
        report.unmatched_input.append(
            _identity_string(ie["fields"]) or ie["key"]
        )

    report.input_fields_never_in_output = sorted(all_input_fields - all_output_fields)
    report.output_fields_never_in_input = sorted(all_output_fields - all_input_fields)

    # ---------------------------------------------------------------
    # Distinct-location comparison (per-site, not per-row).
    # Rolls each side's rows up to a single physical site (city +
    # normalized street address) and compares those counts directly.
    # ---------------------------------------------------------------
    _CITY_STATE_ZIP_RX = re.compile(
        r"([A-Za-z][A-Za-z\.\s]*?)\s*,?\s*([A-Z]{2})\s+\d{5}(?:-\d{4})?",
    )

    def _parse_composite_address(blob: str) -> tuple[str, str]:
        """Pull (street, city) out of a multi-line ADDRESS blob.

        Handles cells where street, ``City, ST ZIP``, and an optional
        descriptor (e.g. building use) are stacked on separate lines
        within a single cell. Returns ('', '') on failure.
        """
        if not isinstance(blob, str):
            return "", ""
        # Split on newlines first; fall back to commas.
        parts = [p.strip() for p in re.split(r"[\r\n]+", blob) if p.strip()]
        if len(parts) < 2:
            parts = [p.strip() for p in blob.split(",") if p.strip()]
        street = parts[0] if parts else ""
        city = ""
        for line in parts[1:]:
            m = _CITY_STATE_ZIP_RX.search(line)
            if m:
                city = m.group(1).strip().rstrip(",")
                break
            # 'City, ST' without a zip code.
            m2 = re.match(r"([A-Za-z][A-Za-z\.\s]*?)\s*,\s*[A-Z]{2}\b", line)
            if m2:
                city = m2.group(1).strip()
                break
        return street, city

    def _site_key_from_fields(f: dict[str, Any]) -> str | None:
        city = _norm_value(f.get("city"))
        raw_addr = f.get("street address") or f.get("address")
        # If the address is a composite blob (multi-line, or contains a
        # city/state/zip pattern) and no separate city field exists,
        # split it so the site key lines up with cleanly-columned data.
        if raw_addr and not city:
            blob = str(raw_addr)
            if "\n" in blob or _CITY_STATE_ZIP_RX.search(blob):
                street, parsed_city = _parse_composite_address(blob)
                if street:
                    raw_addr = street
                if parsed_city:
                    city = _norm_value(parsed_city)
        addr = _address_group_key(raw_addr)
        name = _norm_value(f.get("location name"))
        if city and addr:
            return f"{city}|{addr}"
        if city:
            return f"{city}|"
        if addr:
            return f"|{addr}"
        if name:
            return f"name:{name}"
        return None

    # Display identity for a site key (first row's identity wins).
    in_site_identity: dict[str, str] = {}
    in_site_to_rows: dict[str, list[str]] = {}
    for ie in in_rows:
        sk = _site_key_from_fields(ie["fields"])
        if not sk:
            continue
        in_site_to_rows.setdefault(sk, []).append(ie["key"])
        in_site_identity.setdefault(
            sk, _identity_string(ie["fields"]) or ie["key"]
        )

    out_site_identity: dict[str, str] = {}
    out_site_to_rows: dict[str, list[str]] = {}
    for oe in out_rows:
        sk = _site_key_from_fields(oe["fields"])
        if not sk:
            continue
        out_site_to_rows.setdefault(sk, []).append(oe["key"])
        out_site_identity.setdefault(
            sk, _identity_string(oe["fields"]) or oe["key"]
        )

    # An input site "matches" an output site if any row on the input
    # side matched a row whose site key equals the output site, OR if
    # the two sites share the same site key directly. This handles the
    # case where row-level fuzzy matching collapses several buildings
    # onto one output row.
    row_to_out_site: dict[str, str] = {}
    for sk, keys in out_site_to_rows.items():
        for k in keys:
            row_to_out_site[k] = sk

    in_site_matched_out_sites: dict[str, set[str]] = {}
    for in_key, (out_key, _score) in chosen_in_to_out.items():
        ie = in_index[in_key]
        in_sk = _site_key_from_fields(ie["fields"])
        out_sk = row_to_out_site.get(out_key)
        if in_sk and out_sk:
            in_site_matched_out_sites.setdefault(in_sk, set()).add(out_sk)

    matched_in_sites = set(in_site_matched_out_sites.keys())
    matched_out_sites: set[str] = set()
    for s in in_site_matched_out_sites.values():
        matched_out_sites.update(s)
    # Also count identical site keys present on both sides as matched
    # (covers sites whose rows individually failed fuzzy matching).
    for sk in in_site_to_rows.keys() & out_site_to_rows.keys():
        matched_in_sites.add(sk)
        matched_out_sites.add(sk)

    report.input_distinct_location_count = len(in_site_to_rows)
    report.output_distinct_location_count = len(out_site_to_rows)
    # Number of input sites that resolved to at least one output site.
    # (Output-side coverage is implied by `distinct_locations_only_in_output`.)
    report.distinct_locations_matched = len(matched_in_sites)
    report.distinct_locations_only_in_input = sorted(
        in_site_identity[sk]
        for sk in in_site_to_rows.keys() - matched_in_sites
    )
    report.distinct_locations_only_in_output = sorted(
        out_site_identity[sk]
        for sk in out_site_to_rows.keys() - matched_out_sites
    )

    # Per-location `missing_in_output` / `extra_in_output` lists are dominated
    # by fields that simply don't exist in the other template anywhere. Those
    # are reported once globally in the field-coverage section -- repeating
    # them on every matched location is pure noise.
    global_missing = set(report.input_fields_never_in_output)
    global_extra = set(report.output_fields_never_in_input)
    for a in report.locations:
        if not a.matched:
            continue
        a.missing_in_output = [f for f in a.missing_in_output if f not in global_missing]
        a.extra_in_output = [f for f in a.extra_in_output if f not in global_extra]

    # Portfolio rollup across matched locations: one-line answer to
    # "do the totals add up?" before drilling in.
    rollup_fields = (
        "tiv",
        "building value",
        "machinery eq",
        "equipment value",
        "est replacement cost",
        "stock",
        "bi value",
        "square footage",
    )
    portfolio: dict[str, dict[str, float]] = {}
    for a in report.locations:
        if not a.matched:
            continue
        for fld in rollup_fields:
            iv = _to_number(a.input_fields.get(fld))
            ov = _to_number(a.output_fields.get(fld))
            if iv is None and ov is None:
                continue
            bucket = portfolio.setdefault(
                fld, {"input": 0.0, "output": 0.0, "delta": 0.0}
            )
            if iv is not None:
                bucket["input"] += iv
            if ov is not None:
                bucket["output"] += ov
    for fld, bucket in portfolio.items():
        bucket["delta"] = bucket["output"] - bucket["input"]
    report.portfolio_totals = portfolio

    # Machinery+Equipment reconciliation. Input typically splits values
    # between SOV `machinery eq` and equipment-roster `equipment value` /
    # `est replacement cost`; output rolls them all into `machinery eq`.
    # When the simple diff is large, see whether the combined input matches.
    for a in report.locations:
        if not a.matched:
            continue
        in_mach = _to_number(a.input_fields.get("machinery eq")) or 0.0
        in_equip = _to_number(a.input_fields.get("equipment value")) or 0.0
        in_erc = _to_number(a.input_fields.get("est replacement cost")) or 0.0
        out_mach = _to_number(a.output_fields.get("machinery eq"))
        if out_mach is None or (in_equip + in_erc) == 0:
            continue
        plain_gap = abs(out_mach - in_mach)
        combined = in_mach + in_equip + in_erc
        combined_gap = abs(out_mach - combined)
        # Only report when the gap is real (>$10k) and the combined figure
        # closes it to within 5%.
        if plain_gap > 10000 and combined_gap < max(0.05 * out_mach, 10000):
            report.reconciliation_notes.append(
                {
                    "location": a.identity,
                    "field": "machinery eq",
                    "input_machinery_eq": int(in_mach),
                    "input_equipment_value": int(in_equip),
                    "input_est_replacement_cost": int(in_erc),
                    "input_combined": int(combined),
                    "output_machinery_eq": int(out_mach),
                    "plain_gap": int(plain_gap),
                    "combined_gap": int(combined_gap),
                }
            )

    return report


def render_markdown(report: AuditReport) -> str:
    lines: list[str] = []
    lines.append("# Submission Excel Audit Report\n")

    # Location-count comparison up front -- the headline question is
    # "do the two files describe the same number of distinct sites?"
    lines.append("## Distinct location count\n")
    in_n = report.input_distinct_location_count
    out_n = report.output_distinct_location_count
    delta = out_n - in_n
    if in_n == out_n and not report.distinct_locations_only_in_input \
            and not report.distinct_locations_only_in_output:
        verdict = "MATCH"
    elif in_n == out_n:
        verdict = "EQUAL COUNT, MEMBERSHIP DIFFERS"
    else:
        verdict = "MISMATCH"
    lines.append(f"| | Count |")
    lines.append(f"|---|---:|")
    lines.append(f"| Input distinct locations  | **{in_n}** |")
    lines.append(f"| Output distinct locations | **{out_n}** |")
    lines.append(
        f"| Delta (output − input)    | **{delta:+d}** |"
    )
    lines.append(
        f"| Matched (sites present on both sides) | **{report.distinct_locations_matched}** |"
    )
    lines.append(
        f"| Only in input  | **{len(report.distinct_locations_only_in_input)}** |"
    )
    lines.append(
        f"| Only in output | **{len(report.distinct_locations_only_in_output)}** |"
    )
    lines.append(f"\n**Verdict: {verdict}**\n")

    if report.distinct_locations_only_in_input:
        lines.append("**Locations only in input:**\n")
        for s in report.distinct_locations_only_in_input:
            lines.append(f"- {s}")
        lines.append("")
    if report.distinct_locations_only_in_output:
        lines.append("**Locations only in output:**\n")
        for s in report.distinct_locations_only_in_output:
            lines.append(f"- {s}")
        lines.append("")

    lines.append("## Row counts\n")
    lines.append(
        "_Per-row matching from the per-building input sheet(s) against output rows."
        " A single distinct location may span several rows on each side._\n"
    )
    lines.append(f"- Input distinct locations (grouped, all sheets): **{report.input_location_count}**")
    lines.append(
        f"- Input locations with a numeric TIV: **{report.input_valid_tiv_count}**"
    )
    lines.append(f"- Output rows: **{report.output_location_count}**")
    lines.append(f"- Matched rows: **{report.matched_count}**")
    lines.append(f"- Unmatched input rows: **{len(report.unmatched_input)}**")
    lines.append(f"- Unmatched output rows: **{len(report.unmatched_output)}**\n")
    if report.input_source_sheets:
        lines.append(
            "Per-building input source sheet(s): "
            + ", ".join(f"`{s}`" for s in report.input_source_sheets)
            + "\n"
        )

    lines.append("## Records extracted per input sheet\n")
    for sheet, n in report.sheet_record_counts.items():
        lines.append(f"- `{sheet}`: {n}")
    lines.append("")

    if report.portfolio_totals:
        lines.append("## Portfolio totals (matched locations)\n")
        lines.append("| Field | Input total | Output total | Delta (output − input) |")
        lines.append("|---|---:|---:|---:|")
        for fld in (
            "tiv",
            "building value",
            "machinery eq",
            "equipment value",
            "est replacement cost",
            "stock",
            "bi value",
            "square footage",
        ):
            b = report.portfolio_totals.get(fld)
            if not b:
                continue
            lines.append(
                f"| `{fld}` | {b['input']:,.0f} | {b['output']:,.0f}"
                f" | {b['delta']:+,.0f} |"
            )
        lines.append("")

    if report.reconciliation_notes:
        lines.append("## Reconciliation hints\n")
        lines.append(
            "_Locations where input `machinery eq` alone disagrees with output,"
            " but `machinery eq + equipment value + est replacement cost`"
            " reconciles within 5%._\n"
        )
        lines.append(
            "| Location | Input mach eq | + Equip value | + Est repl cost |"
            " = Combined | Output mach eq | Plain gap | Combined gap |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for n in report.reconciliation_notes:
            lines.append(
                f"| {n['location']} | {n['input_machinery_eq']:,} |"
                f" {n['input_equipment_value']:,} |"
                f" {n['input_est_replacement_cost']:,} |"
                f" {n['input_combined']:,} |"
                f" {n['output_machinery_eq']:,} | {n['plain_gap']:,} |"
                f" {n['combined_gap']:,} |"
            )
        lines.append("")

    if report.unmatched_input:
        lines.append("## Locations in input but missing from output\n")
        for s in report.unmatched_input:
            lines.append(f"- {s}")
        lines.append("")
    if report.input_no_tiv_locations:
        lines.append(
            "## Input locations without a numeric TIV\n"
            "_Groups with no Total Insured Value or fallback financial"
            " total. Typically equipment-only rosters or non-owned"
            " locations that don't appear on the SOV._\n"
        )
        for s in report.input_no_tiv_locations:
            lines.append(f"- {s}")
        lines.append("")
    if report.unmatched_output:
        lines.append("## Rows in output not found in input\n")
        for s in report.unmatched_output:
            lines.append(f"- {s}")
        lines.append("")

    lines.append("## Field coverage\n")
    if report.input_fields_never_in_output:
        lines.append("**Input fields never appearing in output:**")
        for f in report.input_fields_never_in_output:
            lines.append(f"- `{f}`")
        lines.append("")
    if report.output_fields_never_in_input:
        lines.append("**Output fields never appearing in input:**")
        for f in report.output_fields_never_in_input:
            lines.append(f"- `{f}`")
        lines.append("")

    lines.append("## Per-location audit\n")
    for a in report.locations:
        if not (
            a.field_diffs
            or a.missing_in_output
            or a.extra_in_output
            or a.input_conflicts
        ):
            continue
        lines.append(f"### {a.identity or a.key}")
        if a.match_score is not None and a.match_score < 100:
            lines.append(
                f"*Matched via fuzzy score {a.match_score:.0f} → "
                f"`{a.output_identity}`*"
            )
        if a.input_conflicts:
            lines.append("\n**Conflicting values within input sheets:**")
            for fld, vals in a.input_conflicts.items():
                vstr = "; ".join(f"{s}={v!r}" for s, v in vals)
                lines.append(f"- `{fld}`: {vstr}")
        if a.field_diffs:
            lines.append("\n**Field discrepancies (input → output):**")
            lines.append("| Field | Input | Output | Input source(s) |")
            lines.append("|---|---|---|---|")
            for d in a.field_diffs:
                srcs = ", ".join(str(s) for s in d["input_sources"])
                lines.append(
                    f"| `{d['field']}` | {d['input_value']!r} | "
                    f"{d['output_value']!r} | {srcs} |"
                )
        if a.missing_in_output:
            lines.append(
                "\n**Present in input but missing from output:** "
                + ", ".join(f"`{f}`" for f in a.missing_in_output)
            )
        if a.extra_in_output:
            lines.append(
                "\n**Present in output but not in input:** "
                + ", ".join(f"`{f}`" for f in a.extra_in_output)
            )
        lines.append("")

    return "\n".join(lines)


def render_json(report: AuditReport) -> str:
    # Skip rendering-only fields to keep the JSON schema lean.
    _SKIP = {"input_fields", "output_fields", "input_provenance"}

    def to_dict(o: Any) -> Any:
        if hasattr(o, "__dataclass_fields__"):
            return {
                k: to_dict(getattr(o, k))
                for k in o.__dataclass_fields__
                if k not in _SKIP
            }
        if isinstance(o, dict):
            return {k: to_dict(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [to_dict(x) for x in o]
        return o

    return json.dumps(to_dict(report), indent=2, default=str)


def render_xlsx(report: AuditReport, path: str) -> None:
    """Write a multi-sheet workbook for side-by-side review.

    Sheets: Summary, Locations, Field Comparison (colour-coded per cell),
    Unmatched.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    fill_mismatch = PatternFill("solid", fgColor="F8CBAD")
    fill_missing = PatternFill("solid", fgColor="FFE699")
    fill_extra = PatternFill("solid", fgColor="D9D9D9")
    fill_equal = PatternFill("solid", fgColor="E2EFDA")
    wrap = Alignment(wrap_text=True, vertical="top")

    def write_header(ws, headers: list[str]) -> None:
        for i, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=i, value=h)
            c.font = header_font
            c.fill = header_fill
        ws.freeze_panes = "A2"

    def autosize(ws, max_widths: dict[int, int] | None = None) -> None:
        for col_cells in ws.columns:
            col = col_cells[0].column
            longest = 0
            for cell in col_cells:
                v = "" if cell.value is None else str(cell.value)
                longest = max(longest, len(v.splitlines()[0]) if v else 0)
            width = min(longest + 2, (max_widths or {}).get(col, 60))
            ws.column_dimensions[get_column_letter(col)].width = max(width, 10)

    # ---- Summary ----
    ws = wb.active
    ws.title = "Summary"
    rows = [
        ("Metric", "Value"),
        ("Input distinct locations (sites)", report.input_distinct_location_count),
        ("Output distinct locations (sites)", report.output_distinct_location_count),
        (
            "Distinct location delta (output − input)",
            report.output_distinct_location_count
            - report.input_distinct_location_count,
        ),
        ("Distinct locations matched", report.distinct_locations_matched),
        (
            "Distinct locations only in input",
            len(report.distinct_locations_only_in_input),
        ),
        (
            "Distinct locations only in output",
            len(report.distinct_locations_only_in_output),
        ),
        ("", ""),
        ("Input distinct locations (grouped, all sheets)", report.input_location_count),
        ("Output rows", report.output_location_count),
        ("Matched rows", report.matched_count),
        ("Unmatched input rows", len(report.unmatched_input)),
        ("Unmatched output rows", len(report.unmatched_output)),
        ("", ""),
        ("Input sheet", "Records extracted"),
    ]
    for sheet, n in report.sheet_record_counts.items():
        rows.append((sheet, n))
    rows.append(("", ""))
    rows.append(("Input fields never appearing in output", ""))
    for f in report.input_fields_never_in_output:
        rows.append(("", f))
    rows.append(("", ""))
    rows.append(("Output fields never appearing in input", ""))
    for f in report.output_fields_never_in_input:
        rows.append(("", f))
    for i, (a, b) in enumerate(rows, 1):
        ca = ws.cell(row=i, column=1, value=a)
        cb = ws.cell(row=i, column=2, value=b)
        if i == 1 or (
            isinstance(a, str)
            and a
            in {
                "Input sheet",
                "Input fields never appearing in output",
                "Output fields never appearing in input",
                "Metric",
            }
        ):
            ca.font = header_font
            cb.font = header_font
            ca.fill = header_fill
            cb.fill = header_fill
    ws.column_dimensions["A"].width = 45
    ws.column_dimensions["B"].width = 40

    # ---- Locations ----
    ws = wb.create_sheet("Locations")
    headers = [
        "Key",
        "Identity",
        "Matched",
        "Match score",
        "Output identity",
        "# field diffs",
        "# missing in output",
        "# extra in output",
        "# input conflicts",
    ]
    write_header(ws, headers)
    for i, a in enumerate(report.locations, 2):
        ws.cell(row=i, column=1, value=a.key)
        ws.cell(row=i, column=2, value=a.identity)
        ws.cell(row=i, column=3, value="yes" if a.matched else "NO")
        ws.cell(
            row=i,
            column=4,
            value=round(a.match_score, 1) if a.match_score is not None else None,
        )
        ws.cell(row=i, column=5, value=a.output_identity)
        ws.cell(row=i, column=6, value=len(a.field_diffs))
        ws.cell(row=i, column=7, value=len(a.missing_in_output))
        ws.cell(row=i, column=8, value=len(a.extra_in_output))
        ws.cell(row=i, column=9, value=len(a.input_conflicts))
        if not a.matched:
            for col in range(1, len(headers) + 1):
                ws.cell(row=i, column=col).fill = fill_mismatch
        elif a.field_diffs or a.extra_in_output:
            ws.cell(row=i, column=6).fill = (
                fill_mismatch if a.field_diffs else fill_equal
            )
            ws.cell(row=i, column=8).fill = (
                fill_extra if a.extra_in_output else fill_equal
            )
        if a.missing_in_output:
            ws.cell(row=i, column=7).fill = fill_missing
    autosize(ws, {2: 60, 5: 60})

    # ---- Field Comparison ----
    ws = wb.create_sheet("Field Comparison")
    headers = [
        "Location",
        "Field",
        "Input value",
        "Output value",
        "Status",
        "Input source(s)",
    ]
    write_header(ws, headers)
    row_idx = 2
    diff_index: dict[tuple[str, str], dict[str, Any]] = {}
    for a in report.locations:
        for d in a.field_diffs:
            diff_index[(a.key, d["field"])] = d

    for a in report.locations:
        fields = sorted(set(a.input_fields) | set(a.output_fields))
        for fld in fields:
            in_v = a.input_fields.get(fld)
            out_v = a.output_fields.get(fld)
            in_present = fld in a.input_fields and in_v not in (None, "")
            out_present = fld in a.output_fields and out_v not in (None, "")
            if in_present and out_present:
                if (a.key, fld) in diff_index:
                    status = "MISMATCH"
                    fill = fill_mismatch
                else:
                    status = "equal"
                    fill = fill_equal
            elif in_present and not out_present:
                status = "missing in output"
                fill = fill_missing
            elif out_present and not in_present:
                status = "extra in output"
                fill = fill_extra
            else:
                continue
            srcs = a.input_provenance.get(fld, [])
            srcs_str = ", ".join(str(s) for s in srcs)
            ws.cell(row=row_idx, column=1, value=a.identity or a.key)
            ws.cell(row=row_idx, column=2, value=fld)
            ws.cell(row=row_idx, column=3, value=_to_cell(in_v))
            ws.cell(row=row_idx, column=4, value=_to_cell(out_v))
            ws.cell(row=row_idx, column=5, value=status)
            ws.cell(row=row_idx, column=6, value=srcs_str)
            for col in range(1, len(headers) + 1):
                c = ws.cell(row=row_idx, column=col)
                c.fill = fill
                c.alignment = wrap
            row_idx += 1
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_idx - 1}"
    autosize(ws, {1: 50, 3: 40, 4: 40, 6: 40})

    # ---- Unmatched ----
    ws = wb.create_sheet("Unmatched")
    ws.cell(row=1, column=1, value="Side").font = header_font
    ws.cell(row=1, column=2, value="Identity").font = header_font
    ws.cell(row=1, column=1).fill = header_fill
    ws.cell(row=1, column=2).fill = header_fill
    r = 2
    for s in report.unmatched_input:
        ws.cell(row=r, column=1, value="input only")
        ws.cell(row=r, column=2, value=s)
        for col in (1, 2):
            ws.cell(row=r, column=col).fill = fill_missing
        r += 1
    for s in report.unmatched_output:
        ws.cell(row=r, column=1, value="output only")
        ws.cell(row=r, column=2, value=s)
        for col in (1, 2):
            ws.cell(row=r, column=col).fill = fill_extra
        r += 1
    ws.column_dimensions["A"].width = 15
    ws.column_dimensions["B"].width = 80

    wb.save(path)


def _to_cell(v: Any) -> Any:
    """Coerce a value into something Excel will accept."""
    if v is None:
        return None
    if isinstance(v, (int, float, str, bool)):
        return v
    return str(v)
