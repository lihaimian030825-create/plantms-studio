#!/usr/bin/env python
"""Close PubChem, spectral-library, and literature provenance for candidate identities."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        if str(row.get(name, "")).strip():
            return str(row[name]).strip()
    return ""


def number(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def exact_name(value: str) -> bool:
    text = value.strip().lower()
    if not text or any(token in text for token in ["unknown", "unidentified", "broad family"]):
        return False
    family_tokens = ["isomer", "-like", " glycoside", " hexoside", " pentoside", " rutinoside", "compound class", " family"]
    return not any(token in text for token in family_tokens)


def append_token(value: str, token: str) -> str:
    parts = [item for item in value.split(";") if item and item != "-"]
    if token not in parts:
        parts.append(token)
    return ";".join(parts) if parts else "-"


def index_best(rows: list[dict[str, str]], score_fields: list[str]) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    by_feature: dict[str, dict[str, str]] = {}
    by_name: dict[str, dict[str, str]] = {}
    for row in rows:
        fid = first(row, ["feature_id", "peak_id", "query_feature_id"])
        name = first(row, ["query_name", "candidate_name", "library_compound", "compound", "name"]).lower()
        score = max((number(first(row, [field])) or 0.0 for field in score_fields), default=0.0)
        for index, key in [(by_feature, fid), (by_name, name)]:
            if not key:
                continue
            old = index.get(key, {})
            old_score = max((number(first(old, [field])) or 0.0 for field in score_fields), default=-1.0)
            if score > old_score:
                index[key] = row
    return by_feature, by_name


def literature_ms_rank(row: dict[str, str]) -> tuple[int, int, float, int]:
    precision_gate = first(row, ["literature_precursor_precision_gate"])
    status = first(row, ["literature_match_status"])
    status_priority = {
        "strong_literature_ms_match": 10,
        "partial_literature_ms_match": 9,
        "literature_ms_match_polarity_unreported_review": 8,
        "literature_ms_match_medium_precision_review": 7,
        "literature_ms_match_low_precision_screening_only": 6,
        "literature_ms_match_precision_unknown_review": 5,
        "literature_ms1_floor_rescue_review": 4,
        "custom_threshold_literature_screening_only": 3,
        "custom_threshold_single_fragment_review": 2,
        "custom_threshold_precursor_only_review": 1,
        "custom_threshold_missing_traceable_doi_review": 0,
    }.get(status, -1)
    score = number(first(row, ["literature_evidence_score"])) or 0.0
    match_rank = int(number(first(row, ["match_rank"])) or 999999)
    return (
        status_priority,
        1 if precision_gate == "strong_partial_allowed" else 0,
        score,
        -match_rank,
    )


def index_best_literature_ms(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    by_feature: dict[str, dict[str, str]] = {}
    for row in rows:
        fid = first(row, ["feature_id", "peak_id", "query_feature_id"])
        if not fid:
            continue
        old = by_feature.get(fid)
        if old is None or literature_ms_rank(row) > literature_ms_rank(old):
            by_feature[fid] = row
    return by_feature


def lookup(row: dict[str, str], by_feature: dict[str, dict[str, str]], by_name: dict[str, dict[str, str]]) -> dict[str, str]:
    fid = first(row, ["feature_id", "id"])
    if fid and fid in by_feature:
        return by_feature[fid]
    for name in [first(row, ["assigned_conservative_name"]), first(row, ["refined_compound_name"]), first(row, ["initial_annotation"])]:
        if name.lower() in by_name:
            return by_name[name.lower()]
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identities", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--pubchem", type=Path)
    parser.add_argument("--library-matches", type=Path)
    parser.add_argument("--literature", type=Path)
    parser.add_argument("--literature-ms-matches", type=Path)
    parser.add_argument("--strong-library-cosine", type=float, default=0.75)
    parser.add_argument("--min-shared-fragments", type=int, default=3)
    args = parser.parse_args()

    identities = read_csv(args.identities)
    pubchem_feature, pubchem_name = index_best(read_csv(args.pubchem), [])
    library_feature, library_name = index_best(read_csv(args.library_matches), ["cosine", "library_cosine", "score"])
    literature_feature, literature_name = index_best(read_csv(args.literature), [])
    literature_ms_feature = index_best_literature_ms(read_csv(args.literature_ms_matches))
    out: list[dict[str, str]] = []
    for row in identities:
        candidate = first(row, ["assigned_conservative_name", "refined_compound_name", "initial_annotation"])
        pubchem = lookup(row, pubchem_feature, pubchem_name)
        library = lookup(row, library_feature, library_name)
        literature_ms = literature_ms_feature.get(first(row, ["feature_id", "id"]), {})
        literature = literature_ms or lookup(row, literature_feature, literature_name)
        cid = first(pubchem, ["pubchem_cid"])
        pubchem_url = first(pubchem, ["pubchem_url"]) or (f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}" if cid else "")
        cosine = number(first(library, ["cosine", "library_cosine", "score"])) or 0.0
        shared = int(number(first(library, ["shared_bins", "shared_peaks", "matched_peaks"])) or 0)
        strong_library = bool(first(library, ["library_compound", "library_match_name", "name"])) and cosine >= args.strong_library_cosine and shared >= args.min_shared_fragments
        doi = first(literature, ["doi", "DOI"])
        chemical_literature = first(literature, ["chemical_evidence_extracted"]).lower() in {"true", "yes", "1"}
        literature_match_status = first(literature, ["literature_match_status"])
        literature_feature_linked = literature_match_status in {
            "strong_literature_ms_match",
            "partial_literature_ms_match",
        }
        literature_custom_screening = literature_match_status.startswith("custom_threshold_")
        literature_tentative_name = (
            first(literature, ["literature_compound", "candidate_name", "query_name"])
            if literature_match_status == "strong_literature_ms_match"
            else ""
        )
        is_exact = exact_name(candidate)
        if is_exact and (cid or strong_library):
            status = "exact_entity_reference_supported"
            safe_name = candidate
        elif is_exact:
            status = "exact_name_reference_missing_demoted"
            safe_name = re.sub(r"\s+candidate$", "", candidate, flags=re.I).strip() + " isomer/family candidate"
        elif cid or strong_library or literature_feature_linked:
            status = "family_or_isomer_reference_supported"
            safe_name = candidate
        elif doi:
            status = "family_or_isomer_reference_discovery_only"
            safe_name = candidate
        else:
            status = "family_or_unknown_reference_missing"
            safe_name = candidate
        sources = []
        if cid:
            sources.append("PubChem")
        if strong_library:
            sources.append(first(library, ["library", "library_name", "library_file"]) or "experimental_msms_library")
        if doi:
            if literature_feature_linked:
                sources.append("feature_linked_literature_ms_evidence")
            elif literature_custom_screening:
                sources.append("feature_linked_literature_custom_threshold_screening")
            else:
                sources.append("CrossRef_literature_discovery" if not chemical_literature else "chemical_literature_evidence")
        updated = dict(row)
        updated.update(
            {
                "pre_reference_candidate_name": candidate,
                "assigned_conservative_name": safe_name,
                "substance_reference_status": status,
                "substance_reference_sources": ";".join(sources) if sources else "-",
                "substance_pubchem_cid": cid,
                "substance_pubchem_url": pubchem_url,
                "substance_library_name": first(library, ["library_compound", "library_match_name", "name"]),
                "substance_library_cosine": f"{cosine:.3f}" if cosine else "",
                "substance_library_shared_fragments": str(shared) if shared else "",
                "substance_library_reference_status": "strong_experimental_match" if strong_library else "missing_or_below_threshold",
                "substance_library_usi": first(library, ["usi", "spectrum_id"]),
                "substance_literature_doi": doi,
                "substance_literature_url": first(literature, ["doi_url", "publisher_url"]),
                "substance_literature_title": first(literature, ["title", "article_title"]),
                "substance_literature_journal": first(literature, ["journal"]),
                "substance_literature_year": first(literature, ["year"]),
                "substance_literature_pmcid": first(literature, ["pmcid"]),
                "substance_literature_fulltext_url": first(literature, ["fulltext_url"]),
                "substance_literature_source_location": first(literature, ["source_location"]),
                "substance_literature_table_id": first(literature, ["table_id"]),
                "substance_literature_table_row_index": first(literature, ["table_row_index"]),
                "substance_literature_license": first(literature, ["license"]),
                "substance_literature_license_url": first(literature, ["license_url"]),
                "substance_literature_commercial_use_allowed": first(literature, ["commercial_use_allowed"]),
                "substance_literature_distribution_scope": first(
                    literature, ["distribution_scope", "evidence_library_scope"]
                ),
                "substance_literature_bundled_distribution_allowed": first(
                    literature, ["bundled_distribution_allowed"]
                ),
                "substance_literature_xml_sha256": first(literature, ["xml_sha256"]),
                "substance_literature_source_type": first(literature, ["source_type"]),
                "substance_literature_candidate": first(
                    literature, ["literature_compound", "candidate_name", "query_name"]
                ),
                "substance_literature_tentative_name": literature_tentative_name,
                "substance_literature_identity_use": (
                    "paper_tentative_candidate_not_confirmation"
                    if literature_tentative_name
                    else "custom_threshold_screening_only_not_name_bearing"
                    if literature_custom_screening
                    else "review_only_not_name_bearing"
                    if literature_feature_linked
                    else "not_feature_linked"
                ),
                "substance_literature_possible_exact_name": first(
                    literature, ["literature_possible_exact_name", "possible_exact_name"]
                ),
                "substance_literature_match_status": literature_match_status,
                "substance_literature_name_relation": first(
                    literature, ["candidate_name_relation"]
                ),
                "substance_literature_reference_precursor_mz": first(
                    literature, ["literature_precursor_mz"]
                ),
                "substance_literature_formula": first(
                    literature, ["literature_formula", "formula", "molecular_formula"]
                ),
                "substance_literature_adduct": first(
                    literature, ["literature_adduct", "adduct", "formula_validation_adduct"]
                ),
                "substance_literature_precursor_precision_class": first(
                    literature, ["literature_precursor_precision_class"]
                ),
                "substance_literature_precursor_reported_precision_class": first(
                    literature, ["literature_precursor_reported_precision_class"]
                ),
                "substance_literature_precursor_decimal_places": first(
                    literature, ["literature_precursor_decimal_places"]
                ),
                "substance_literature_precursor_cell_raw": first(
                    literature, ["literature_precursor_cell_raw"]
                ),
                "substance_literature_precursor_precision_gate": first(
                    literature, ["literature_precursor_precision_gate"]
                ),
                "substance_literature_precursor_precision_basis": first(
                    literature, ["literature_precursor_precision_basis"]
                ),
                "substance_literature_precursor_ppm_error": first(
                    literature, ["precursor_ppm_error"]
                ),
                "substance_literature_precursor_strict_ppm_pass": first(
                    literature, ["literature_precursor_strict_ppm_pass"]
                ),
                "substance_literature_ms1_match_mode": first(
                    literature, ["literature_ms1_match_mode"]
                ),
                "substance_literature_ms1_match_value": first(
                    literature, ["literature_ms1_match_value"]
                ),
                "substance_literature_ms2_match_mode": first(
                    literature, ["literature_ms2_match_mode"]
                ),
                "substance_literature_ms2_match_value": first(
                    literature, ["literature_ms2_match_value"]
                ),
                "substance_literature_custom_threshold_screening_only": first(
                    literature, ["literature_custom_threshold_screening_only"]
                ),
                "substance_literature_matched_fragments": first(
                    literature, ["matched_fragments"]
                ),
                "substance_literature_reference_fragments": first(
                    literature, ["literature_fragments"]
                ),
                "substance_literature_shared_fragment_count": first(
                    literature, ["shared_fragment_count"]
                ),
                "substance_literature_fragment_coverage": first(
                    literature, ["fragment_coverage"]
                ),
                "substance_literature_evidence_score": first(
                    literature, ["literature_evidence_score"]
                ),
                "substance_literature_evidence_status": (
                    "feature_linked_ms_evidence"
                    if literature_feature_linked
                    else "feature_linked_custom_threshold_screening_only"
                    if literature_custom_screening
                    else "chemical_fields_extracted"
                    if chemical_literature
                    else "discovery_only_not_identity_proof"
                    if doi
                    else "missing"
                ),
            }
        )
        if status == "exact_name_reference_missing_demoted":
            updated["identity_blockers"] = append_token(first(updated, ["identity_blockers"]), "exact_name_missing_reference_entity")
            updated["identity_evidence_confidence"] = "low_family_or_review_candidate"
        out.append(updated)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    output = args.out_dir / "substance_reference_evidence.csv"
    write_csv(output, out)
    counts = Counter(row["substance_reference_status"] for row in out)
    summary = {
        "status": "complete_substance_reference_closure",
        "input_rows": len(out),
        "reference_status_counts": dict(counts),
        "exact_names_missing_reference_demoted": counts.get("exact_name_reference_missing_demoted", 0),
        "hard_statement": "PubChem, library, and literature references support provenance but never override raw peak or MS1-MS2 gates.",
        "output": str(output),
    }
    (args.out_dir / "substance_reference_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

