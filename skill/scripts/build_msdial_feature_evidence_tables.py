#!/usr/bin/env python
"""Build final evidence tables from MS-DIAL feature-linked row evidence."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(str(value).strip())
    except Exception:
        return None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def within_mz(observed: float, expected: float, ppm: float, abs_da: float) -> bool:
    return abs(observed - expected) <= max(abs_da, expected * ppm / 1_000_000.0)


def best_match(
    feature_mz: float | None,
    feature_rt: float | None,
    rows: list[dict[str, str]],
    mz_columns: list[str],
    rt_columns: list[str],
    ppm: float,
    abs_da: float,
    rt_tol: float,
) -> dict[str, str]:
    if feature_mz is None:
        return {}
    best: tuple[float, dict[str, str]] | None = None
    for row in rows:
        mz = first_float(row, mz_columns)
        if mz is None or not within_mz(mz, feature_mz, ppm, abs_da):
            continue
        rt = first_float(row, rt_columns)
        rt_delta = 999.0
        if feature_rt is not None and rt is not None:
            rt_delta = abs(rt - feature_rt)
            if rt_delta > rt_tol:
                continue
        score = rt_delta + abs(ppm_error(feature_mz, mz)) / 1000.0
        if best is None or score < best[0]:
            best = (score, row)
    return best[1] if best else {}


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        if name in row and row[name] not in {None, ""}:
            return row[name]
    lower = {key.lower(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    return ""


def first_float(row: dict[str, str], names: list[str]) -> float | None:
    return to_float(first(row, names))


def has_diagnostic_target(row: dict[str, str]) -> bool:
    call = row.get("target_backsearch_call", "")
    return "diagnostic" in call or bool(row.get("diagnostic_hits", "").strip())


def is_strong_bucket(bucket: str) -> bool:
    return bucket == "strict_feature_ms2_eic_pass"


def is_review_bucket(bucket: str) -> bool:
    return bucket in {
        "ms2_present_eic_pass_review_linkage",
        "linked_ms2_eic_or_peak_review",
        "ms2_present_review",
    }


def pick_name(rule: dict[str, str], target: dict[str, str], library: dict[str, str]) -> tuple[str, str, str]:
    if target and has_diagnostic_target(target):
        return target.get("compound", ""), "target_backsearch_diagnostic", target.get("target_backsearch_call", "")
    if rule:
        return rule.get("annotation", ""), "diagnostic_rule", rule.get("evidence_note", "")
    if library:
        return library.get("library_compound", ""), "public_library_review", library.get("library", "")
    return "", "unknown_feature", ""


def index_by_feature_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        fid = first(row, ["feature_id", "feature_id_audit"])
        if fid and fid not in out:
            out[fid] = row
    return out


def evidence_bucket(step4_bucket: str, name_source: str, rule: dict[str, str], target: dict[str, str], library: dict[str, str]) -> str:
    has_raw_name = name_source in {"target_backsearch_diagnostic", "diagnostic_rule"}
    if is_strong_bucket(step4_bucket) and has_raw_name:
        return "manuscript_main_tentative_limited"
    if is_review_bucket(step4_bucket) and (has_raw_name or library):
        return "supplementary_high_priority_review"
    if is_strong_bucket(step4_bucket) and library:
        return "supplementary_high_priority_review"
    if has_raw_name or library:
        return "supplementary_review_or_internal"
    return "unknown_or_internal_feature"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build(args: argparse.Namespace) -> dict[str, Any]:
    features = read_csv(args.msdial_step4_features)
    rules = read_csv(args.rule_matches)
    targets = read_csv(args.target_backsearch)
    libraries = read_csv(args.public_library)
    isotope_groups = index_by_feature_id(read_csv(args.isotope_adduct_groups))
    eic_audit = index_by_feature_id(read_csv(args.eic_audit))
    rows: list[dict[str, Any]] = []

    for feature in features:
        mz = to_float(feature.get("mz"))
        rt = to_float(feature.get("rt_apex_min") or feature.get("rt_min"))
        rule = best_match(mz, rt, rules, ["precursor_mz", "matched_target_mz"], ["rt_min"], args.ppm, args.abs_da, args.rt_tolerance_min)
        target = best_match(mz, rt, targets, ["best_mz", "target_mz"], ["best_rt_min", "target_rt_min"], args.ppm, args.abs_da, args.rt_tolerance_min)
        library = best_match(mz, rt, libraries, ["feature_mz", "library_mz"], ["rt_min"], args.ppm, args.abs_da, args.rt_tolerance_min)
        feature_id = feature.get("feature_id", "")
        group = isotope_groups.get(feature_id, {})
        eic = eic_audit.get(feature_id, {})

        name, name_source, name_note = pick_name(rule, target, library)
        bucket = evidence_bucket(feature.get("step4_row_bucket", ""), name_source, rule, target, library)
        ms2_fragments = rule.get("top_ms2_fragments") or target.get("best_top_ms2_fragments") or ""
        formula = library.get("formula", "")
        out = {
            "feature_id": feature_id,
            "rt_min": feature.get("rt_apex_min") or feature.get("rt_min", ""),
            "mz": feature.get("mz", ""),
            "height": feature.get("height", ""),
            "adduct": feature.get("adduct", ""),
            "feature_group_id": group.get("feature_group_id", ""),
            "representative_feature_id": group.get("representative_feature_id", ""),
            "group_size": group.get("group_size", ""),
            "group_relations": group.get("group_relations", ""),
            "dedup_action": group.get("dedup_action", ""),
            "mgf_link_status": feature.get("mgf_link_status", ""),
            "linked_mgf_precursor_mz": feature.get("linked_mgf_precursor_mz", ""),
            "linked_mgf_rt_min": feature.get("linked_mgf_rt_min", ""),
            "linked_mgf_mz_error_ppm": feature.get("linked_mgf_mz_error_ppm", ""),
            "linked_mgf_rt_delta_min": feature.get("linked_mgf_rt_delta_min", ""),
            "linked_mgf_fragment_count": feature.get("linked_mgf_fragment_count", ""),
            "peak_evidence_status": feature.get("peak_evidence_status", ""),
            "feature_qc_status": feature.get("feature_qc_status", ""),
            "step4_row_bucket": feature.get("step4_row_bucket", ""),
            "eic_status": eic.get("eic_status", ""),
            "local_peak_status": eic.get("local_peak_status", ""),
            "local_signal_to_noise": eic.get("local_signal_to_noise", ""),
            "neighbor_dominance_ratio": eic.get("neighbor_dominance_ratio", ""),
            "eic_shape_flags": eic.get("shape_flags", ""),
            "local_shape_flags": eic.get("local_shape_flags", ""),
            "tentative_identification": name,
            "conservative_identification": name if name_source != "public_library_review" else f"library candidate: {name}",
            "name_source": name_source,
            "name_evidence_note": name_note,
            "chemical_formula": formula,
            "ms2_fragments": ms2_fragments,
            "rule_annotation": rule.get("annotation", ""),
            "rule_class": rule.get("class", ""),
            "rule_mass_error_ppm": rule.get("mass_error_ppm", ""),
            "target_compound": target.get("compound", ""),
            "target_backsearch_call": target.get("target_backsearch_call", ""),
            "target_diagnostic_hits": target.get("diagnostic_hits", ""),
            "library_compound": library.get("library_compound", ""),
            "library": library.get("library", ""),
            "library_cosine": library.get("cosine", ""),
            "library_shared_bins": library.get("shared_bins", ""),
            "library_usi": library.get("usi", ""),
            "final_bucket": bucket,
            "limitations": "tentative_without_standards; no_blank_qc_filter; no_pda_dad; no_sirius_summary",
        }
        rows.append(out)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "msdial_feature_evidence_matrix.csv", rows)
    main = [row for row in rows if row["final_bucket"] == "manuscript_main_tentative_limited"]
    review = [row for row in rows if row["final_bucket"] in {"supplementary_high_priority_review", "supplementary_review_or_internal"}]
    unknown = [row for row in rows if row["final_bucket"] == "unknown_or_internal_feature"]
    write_csv(out_dir / "msdial_manuscript_main_tentative_limited.csv", main)
    write_csv(out_dir / "msdial_supplementary_review.csv", review)
    write_csv(out_dir / "msdial_unknown_or_internal_features.csv", unknown)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["final_bucket"]] = counts.get(row["final_bucket"], 0) + 1
    summary = {
        "input_features": len(features),
        "evidence_matrix_rows": len(rows),
        "bucket_counts": counts,
        "main_tentative_limited_rows": len(main),
        "main_nonredundant_feature_groups": len(
            {
                row.get("feature_group_id") or row.get("feature_id")
                for row in main
                if not row.get("dedup_action") or row.get("feature_id") == row.get("representative_feature_id") or row.get("dedup_action") == "single_feature"
            }
        ),
        "supplementary_review_rows": len(review),
        "unknown_or_internal_rows": len(unknown),
        "strict_ms_dial_feature_source": str(args.msdial_step4_features),
        "limitations": [
            "No authentic standards: no Level 1 confirmation.",
            "No blank/QC/replicates: no background or reproducibility filtering.",
            "No PDA/DAD: lambda max remains unavailable.",
            "No SIRIUS summary: CSI/CANOPUS evidence not merged.",
            "Library names are review evidence unless raw diagnostic evidence also agrees.",
        ],
    }
    (out_dir / "msdial_feature_final_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Build final candidate tables from MS-DIAL feature-linked evidence.")
    parser.add_argument("--msdial-step4-features", required=True, type=Path)
    parser.add_argument("--rule-matches", type=Path)
    parser.add_argument("--target-backsearch", type=Path)
    parser.add_argument("--public-library", type=Path)
    parser.add_argument("--isotope-adduct-groups", type=Path)
    parser.add_argument("--eic-audit", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--abs-da", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    args = parser.parse_args()
    build(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
