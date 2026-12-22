from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


TRI_ROUTE_SCHEMA_VERSION = 1
TRI_ROUTE_PROMPT_VERSION = "plantms.tri-route/v1"

MS_FIELDS = (
    "doi", "paper_title", "journal", "year", "compound_name", "inchikey", "smiles", "pubchem_cid",
    "formula", "precursor_mz", "diagnostic_ms2", "ion_mode", "adduct", "rt_min", "collision_energy",
    "instrument", "confirmation_method", "table_id", "table_row_index", "source_location",
)
ACTIVITY_FIELDS = (
    "doi", "paper_title", "journal", "year", "activity_object", "activity_subject", "inchikey", "smiles",
    "pubchem_cid", "endpoint", "endpoint_raw", "activity_value_raw", "activity_value", "activity_relation",
    "activity_unit_raw", "activity_unit_normalized", "target_id", "assay_target", "assay_method",
    "sample_concentration", "reaction_time", "positive_control", "replicate_count", "error_value",
    "sample_label", "fraction_label", "table_id", "table_row_index", "table_column_index", "source_location",
)
CONTENT_FIELDS = (
    "doi", "paper_title", "journal", "year", "sample_label", "fraction_label", "analyte_name", "inchikey",
    "smiles", "pubchem_cid", "formula", "content_metric", "content_value_raw", "content_value",
    "content_unit_raw", "content_unit_normalized", "quantification_method", "replicate_count", "error_value",
    "table_id", "table_row_index", "table_column_index", "source_location",
)

TRI_ROUTE_EXTRACTION_INSTRUCTIONS = f"""You extract explicit evidence from one scientific source fragment for PlantMS.
Return one JSON object with exactly three array keys: ms_evidence, compound_or_mixture_activity, mixture_composition.
Each ms_evidence object has exactly these string keys: {', '.join(MS_FIELDS)}.
Each compound_or_mixture_activity object has exactly these string keys: {', '.join(ACTIVITY_FIELDS)}.
Each mixture_composition object has exactly these string keys: {', '.join(CONTENT_FIELDS)}.
Rules:
- Extract each explicit source row into every applicable route in one pass. Do not infer missing values.
- MS evidence requires an explicit compound/family name, one precursor m/z, and explicit lower-mass MS2 product ions.
- activity_object must be compound, sample, fraction, extract, or material and must describe the actually tested object.
- mixture composition requires an explicit sample/fraction label and an explicit peak area, relative abundance, or content value.
- A study reporting compounds and extract activity is co-occurrence only. Never assign extract activity to a compound.
- Keep raw units and values. Put a normalized value/unit only when the conversion is explicit and unambiguous.
- Keep unresolved family/isomer wording exactly as reported.
- Preserve table, row, column, page, or figure location. Use empty strings for fields not explicitly reported.
- Do not add commentary or markdown.
"""

ROUTE_FIELDS = {
    "ms": MS_FIELDS,
    "activity": ACTIVITY_FIELDS,
    "content": CONTENT_FIELDS,
}
ROUTE_OUTPUT_KEYS = {
    "ms": "ms_evidence",
    "activity": "compound_or_mixture_activity",
    "content": "mixture_composition",
}


def route_extraction_instructions(route: str) -> str:
    if route not in ROUTE_FIELDS:
        raise ValueError(f"invalid_route:{route}")
    output_key = ROUTE_OUTPUT_KEYS[route]
    fields = ROUTE_FIELDS[route]
    route_rules = {
        "ms": (
            "Extract only explicit experimental or literature LC-MS/MS rows. Each admitted candidate needs a "
            "reported compound/family name, precursor m/z, and explicit lower-mass product ions."
        ),
        "activity": (
            "Extract every explicit quantitative assay row. activity_object must identify the object actually tested: "
            "compound, sample, fraction, extract, or material. Never assign extract activity to a compound."
        ),
        "content": (
            "Extract explicit sample/fraction composition rows with an analyte and peak area, relative abundance, or "
            "content value. Preserve the exact sample_label/fraction_label needed for activity pairing."
        ),
    }[route]
    return f"""You extract the {route} evidence route from one scientific source fragment for PlantMS.
Return one JSON object with exactly one array key: {output_key}.
Each array object has exactly these string keys: {', '.join(fields)}.
Rules:
- {route_rules}
- Extract only values explicitly present in the supplied text. Never infer missing identities, units, or relations.
- Keep raw values and units. Normalize only when conversion is explicit and unambiguous.
- Preserve unresolved family/isomer wording exactly as reported.
- Preserve table, row, column, page, or figure location. Use empty strings for unreported fields.
- Do not add commentary or markdown.
"""


@dataclass(frozen=True)
class TriRoutePayload:
    ms_rows: tuple[dict[str, str], ...] = ()
    activity_rows: tuple[dict[str, str], ...] = ()
    content_rows: tuple[dict[str, str], ...] = ()

    @property
    def total_rows(self) -> int:
        return len(self.ms_rows) + len(self.activity_rows) + len(self.content_rows)

    def to_cache(self) -> dict[str, Any]:
        return {
            "schema_version": TRI_ROUTE_SCHEMA_VERSION,
            "prompt_version": TRI_ROUTE_PROMPT_VERSION,
            "ms_evidence": list(self.ms_rows),
            "compound_or_mixture_activity": list(self.activity_rows),
            "mixture_composition": list(self.content_rows),
        }


def _clean(value: Any) -> str:
    if isinstance(value, list):
        return ";".join(_clean(item) for item in value if _clean(item))
    return str(value or "").strip()


def _stable_source_id(route: str, source_hash: str, location: str, row: dict[str, str], ordinal: int) -> str:
    identity = "\x1f".join(
        [route, source_hash, location, str(ordinal), row.get("table_id", ""), row.get("table_row_index", ""),
         row.get("table_column_index", ""), row.get("compound_name", ""), row.get("activity_subject", ""),
         row.get("analyte_name", ""), row.get("endpoint", "")]
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _normalize_rows(
    values: Any,
    fields: tuple[str, ...],
    *,
    route: str,
    source_file: Path,
    source_sha256: str,
    source_location: str,
    document_doi: str,
    model: str,
) -> tuple[dict[str, str], ...]:
    if not isinstance(values, list):
        raise ValueError(f"invalid_{route}_array")
    rows: list[dict[str, str]] = []
    expected = set(fields)
    for ordinal, value in enumerate(values, 1):
        if not isinstance(value, dict) or set(value) != expected:
            raise ValueError(f"invalid_{route}_row_schema")
        row = {field: _clean(value.get(field)) for field in fields}
        row["doi"] = row.get("doi", "") or document_doi
        row["source_location"] = row.get("source_location", "") or source_location
        row["source_file"] = str(source_file)
        row["source_sha256"] = source_sha256
        row["source_type"] = "ai_tri_route_extraction"
        row["extraction_method"] = TRI_ROUTE_PROMPT_VERSION
        row["extraction_model"] = model
        row["distribution_scope"] = "user_private_local_only"
        row["bundled_distribution_allowed"] = "false"
        source_id = _stable_source_id(route, source_sha256, source_location, row, ordinal)
        if route == "ms":
            row["source_id"] = source_id
        elif route == "activity":
            row["assay_id"] = source_id
        else:
            row["content_id"] = source_id
        rows.append(row)
    return tuple(rows)


def normalize_ai_payload(
    payload: dict[str, Any],
    *,
    source_file: Path,
    source_sha256: str,
    source_location: str,
    document_doi: str,
    model: str,
) -> TriRoutePayload:
    if set(payload) != {"ms_evidence", "compound_or_mixture_activity", "mixture_composition"}:
        raise ValueError("invalid_tri_route_top_level_schema")
    return TriRoutePayload(
        ms_rows=_normalize_rows(
            payload["ms_evidence"], MS_FIELDS, route="ms", source_file=source_file,
            source_sha256=source_sha256, source_location=source_location, document_doi=document_doi, model=model,
        ),
        activity_rows=_normalize_rows(
            payload["compound_or_mixture_activity"], ACTIVITY_FIELDS, route="activity", source_file=source_file,
            source_sha256=source_sha256, source_location=source_location, document_doi=document_doi, model=model,
        ),
        content_rows=_normalize_rows(
            payload["mixture_composition"], CONTENT_FIELDS, route="content", source_file=source_file,
            source_sha256=source_sha256, source_location=source_location, document_doi=document_doi, model=model,
        ),
    )


def normalize_ai_route_payload(
    payload: dict[str, Any],
    *,
    route: str,
    source_file: Path,
    source_sha256: str,
    source_location: str,
    document_doi: str,
    model: str,
) -> TriRoutePayload:
    if route not in ROUTE_FIELDS:
        raise ValueError(f"invalid_route:{route}")
    output_key = ROUTE_OUTPUT_KEYS[route]
    if set(payload) != {output_key}:
        raise ValueError(f"invalid_{route}_top_level_schema")
    rows = _normalize_rows(
        payload[output_key], ROUTE_FIELDS[route], route=route, source_file=source_file,
        source_sha256=source_sha256, source_location=source_location,
        document_doi=document_doi, model=model,
    )
    if route == "ms":
        return TriRoutePayload(ms_rows=rows)
    if route == "activity":
        return TriRoutePayload(activity_rows=rows)
    return TriRoutePayload(content_rows=rows)


def payload_from_cache(value: dict[str, Any]) -> TriRoutePayload | None:
    if value.get("schema_version") != TRI_ROUTE_SCHEMA_VERSION or value.get("prompt_version") != TRI_ROUTE_PROMPT_VERSION:
        return None
    try:
        return TriRoutePayload(
            ms_rows=tuple({str(k): _clean(v) for k, v in row.items()} for row in value["ms_evidence"]),
            activity_rows=tuple({str(k): _clean(v) for k, v in row.items()} for row in value["compound_or_mixture_activity"]),
            content_rows=tuple({str(k): _clean(v) for k, v in row.items()} for row in value["mixture_composition"]),
        )
    except (KeyError, TypeError):
        return None


def _number(value: str) -> float | None:
    try:
        return float(str(value or "").strip())
    except (TypeError, ValueError):
        return None


def _masses(value: str) -> list[float]:
    masses: list[float] = []
    for token in re.split(r"[;,\s]+", str(value or "").strip()):
        number = _number(token)
        if number is not None and number > 0:
            masses.append(number)
    return masses


def validate_payload(payload: TriRoutePayload) -> tuple[TriRoutePayload, tuple[dict[str, str], ...]]:
    accepted_ms: list[dict[str, str]] = []
    accepted_activity: list[dict[str, str]] = []
    accepted_content: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    for row in payload.ms_rows:
        precursor = _number(row.get("precursor_mz", ""))
        fragments = _masses(row.get("diagnostic_ms2", ""))
        reasons: list[str] = []
        if not row.get("doi"): reasons.append("missing_doi")
        if not row.get("compound_name"): reasons.append("missing_compound_name")
        if precursor is None or precursor <= 0: reasons.append("missing_or_invalid_precursor")
        if precursor is not None and not any(mass < precursor - 0.2 for mass in fragments): reasons.append("missing_lower_mass_ms2")
        if reasons:
            rejected.append({"route": "ms", "source_id": row.get("source_id", ""), "reason": ";".join(reasons), **row})
        else:
            accepted_ms.append(row)
    allowed_objects = {"compound", "sample", "fraction", "extract", "material"}
    for row in payload.activity_rows:
        activity_object = row.get("activity_object", "").casefold()
        reasons = []
        if not row.get("doi"): reasons.append("missing_doi")
        if activity_object not in allowed_objects: reasons.append("invalid_activity_object")
        if not row.get("activity_subject"): reasons.append("missing_activity_subject")
        if not row.get("endpoint"): reasons.append("missing_endpoint")
        if _number(row.get("activity_value", "")) is None and _number(row.get("activity_value_raw", "")) is None:
            reasons.append("missing_numeric_activity_value")
        if reasons:
            rejected.append({"route": "activity", "source_id": row.get("assay_id", ""), "reason": ";".join(reasons), **row})
        else:
            accepted_activity.append(row)
    for row in payload.content_rows:
        reasons = []
        if not row.get("doi"): reasons.append("missing_doi")
        if not (row.get("sample_label") or row.get("fraction_label")): reasons.append("missing_sample_or_fraction")
        if not row.get("analyte_name"): reasons.append("missing_analyte")
        if not row.get("content_metric"): reasons.append("missing_content_metric")
        if _number(row.get("content_value", "")) is None and _number(row.get("content_value_raw", "")) is None:
            reasons.append("missing_numeric_content_value")
        if reasons:
            rejected.append({"route": "content", "source_id": row.get("content_id", ""), "reason": ";".join(reasons), **row})
        else:
            accepted_content.append(row)
    return TriRoutePayload(tuple(accepted_ms), tuple(accepted_activity), tuple(accepted_content)), tuple(rejected)


def merge_payloads(payloads: Iterable[TriRoutePayload]) -> TriRoutePayload:
    route_rows: list[list[dict[str, str]]] = [[], [], []]
    seen: list[set[str]] = [set(), set(), set()]
    for payload in payloads:
        for index, rows in enumerate((payload.ms_rows, payload.activity_rows, payload.content_rows)):
            key_field = ("source_id", "assay_id", "content_id")[index]
            for row in rows:
                key = row.get(key_field, "") or json.dumps(row, sort_keys=True, ensure_ascii=False)
                if key in seen[index]:
                    continue
                seen[index].add(key)
                route_rows[index].append(row)
    return TriRoutePayload(tuple(route_rows[0]), tuple(route_rows[1]), tuple(route_rows[2]))


def standardized_table_payload(path: Path, rows: Iterable[dict[str, Any]]) -> TriRoutePayload:
    """Route already-structured CSV/TSV rows without asking a model to reinterpret them."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    ms_rows: list[dict[str, str]] = []
    activity_rows: list[dict[str, str]] = []
    content_rows: list[dict[str, str]] = []
    for ordinal, raw in enumerate(rows, 1):
        lowered = {str(key).strip().casefold(): _clean(value) for key, value in raw.items()}
        common = {
            "source_file": str(path), "source_sha256": digest, "source_type": "deterministic_structured_table",
            "extraction_method": TRI_ROUTE_PROMPT_VERSION, "extraction_model": "local_deterministic",
            "distribution_scope": "user_private_local_only", "bundled_distribution_allowed": "false",
        }
        doi = lowered.get("doi") or lowered.get("source_doi", "")
        location = lowered.get("source_location") or f"row:{ordinal}"
        if any(key in lowered for key in ("precursor_mz", "diagnostic_ms2", "fragments")):
            row = {field: lowered.get(field.casefold(), "") for field in MS_FIELDS}
            row["diagnostic_ms2"] = row["diagnostic_ms2"] or lowered.get("fragments", "")
            row["doi"] = row["doi"] or doi
            row["source_location"] = row["source_location"] or location
            row.update(common)
            row["source_id"] = _stable_source_id("ms", digest, location, row, ordinal)
            ms_rows.append(row)
        if any(key in lowered for key in ("activity_object", "activity_value", "endpoint", "assay_method")):
            row = {field: lowered.get(field.casefold(), "") for field in ACTIVITY_FIELDS}
            row["activity_subject"] = row["activity_subject"] or lowered.get("compound_name", "") or lowered.get("subject", "")
            row["activity_value"] = row["activity_value"] or lowered.get("value_normalized", "")
            row["activity_value_raw"] = row["activity_value_raw"] or lowered.get("value_raw", "")
            row["activity_unit_normalized"] = row["activity_unit_normalized"] or lowered.get("unit_normalized", "")
            row["activity_unit_raw"] = row["activity_unit_raw"] or lowered.get("unit_raw", "")
            row["doi"] = row["doi"] or doi
            row["source_location"] = row["source_location"] or location
            row.update(common)
            row["assay_id"] = lowered.get("assay_id", "") or _stable_source_id("activity", digest, location, row, ordinal)
            activity_rows.append(row)
        if any(key in lowered for key in ("content_metric", "content_value", "quantification_method")):
            row = {field: lowered.get(field.casefold(), "") for field in CONTENT_FIELDS}
            row["content_value"] = row["content_value"] or lowered.get("value_normalized", "")
            row["content_value_raw"] = row["content_value_raw"] or lowered.get("value_raw", "")
            row["content_unit_normalized"] = row["content_unit_normalized"] or lowered.get("unit_normalized", "")
            row["content_unit_raw"] = row["content_unit_raw"] or lowered.get("unit_raw", "")
            row["doi"] = row["doi"] or doi
            row["source_location"] = row["source_location"] or location
            row.update(common)
            row["content_id"] = lowered.get("content_id", "") or _stable_source_id("content", digest, location, row, ordinal)
            content_rows.append(row)
    return TriRoutePayload(tuple(ms_rows), tuple(activity_rows), tuple(content_rows))


def write_csv(path: Path, rows: Iterable[dict[str, str]]) -> None:
    materialized = list(rows)
    fields: list[str] = []
    for row in materialized:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = ["status"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(materialized)
