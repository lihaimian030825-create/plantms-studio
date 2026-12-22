#!/usr/bin/env python3
"""Build a count ladder and curation-gap audit for LC-MS/MS candidate tables."""

import argparse
import csv
import json
import re
from pathlib import Path


def read_csv(path):
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def first_value(row, names):
    for name in names:
        if name in row and str(row[name]).strip():
            return str(row[name]).strip()
    return ""


def feature_key(row):
    return first_value(row, ["feature_id", "peak_id", "id", "feature", "PeakID", "Peak ID"])


def normalized_name(row):
    name = first_value(
        row,
        [
            "conservative_identification",
            "identification",
            "best_library_compound",
            "annotation",
            "library_compound",
            "name",
        ],
    )
    name = name.split("|", 1)[0]
    name = re.sub(r"\([^)]*\)", " ", name)
    name = re.sub(r"\b(candidate|isomer|tentative|ambiguous)\b", " ", name, flags=re.I)
    name = re.sub(r"[^a-z0-9]+", " ", name.lower())
    return " ".join(name.split())


def count_nonredundant(rows):
    names = {normalized_name(row) for row in rows if normalized_name(row)}
    return len(names)


def as_float(value):
    try:
        return float(str(value).strip())
    except Exception:
        return None


def excluded_reason(row, formatted_names):
    name = normalized_name(row)
    mz = as_float(first_value(row, ["precursor_mz", "feature_mz", "mz", "MS", "ms"]))
    ppm = as_float(first_value(row, ["mass_error_ppm", "error", "ppm"]))
    cosine = as_float(first_value(row, ["cosine", "score"]))
    shared = as_float(first_value(row, ["shared_bins", "shared_fragments", "shared"]))

    if ppm is not None and abs(ppm) > 10:
        return "ppm_borderline"
    if cosine is not None and cosine < 0.75:
        return "weak_library_support"
    if shared is not None and shared < 4:
        return "weak_or_sparse_ms2_match"
    if mz is not None and (abs(mz - 303.05) < 0.08 or abs(mz - 317.07) < 0.08):
        return "possible_aglycone_or_in_source_fragment_needs_peakview"
    if name and name in formatted_names:
        return "duplicate_or_rt_isomer_not_in_formatted_table"
    return "credible_candidate_needs_peakview_or_manual_table_review"


def rescue_condition(reason):
    mapping = {
        "ppm_borderline": "confirm precursor assignment, isotope/adduct, and MS1-MS2 alignment",
        "weak_library_support": "support with PeakView EIC, stronger library/SIRIUS, or standard/RT anchor",
        "weak_or_sparse_ms2_match": "confirm diagnostic fragments and peak shape manually",
        "possible_aglycone_or_in_source_fragment_needs_peakview": "use PeakView to decide real chromatographic peak vs in-source fragment",
        "duplicate_or_rt_isomer_not_in_formatted_table": "resolve duplicate/isomer status with RT anchors, standards, or PeakView",
        "credible_candidate_needs_peakview_or_manual_table_review": "review EIC/blank/QC and decide main table vs supplementary",
    }
    return mapping.get(reason, "manual evidence review needed")


def suggested_destination(reason):
    if reason in {"weak_library_support", "weak_or_sparse_ms2_match", "ppm_borderline"}:
        return "supplementary_low_or_review"
    if reason == "credible_candidate_needs_peakview_or_manual_table_review":
        return "supplementary_high_priority_review"
    return "supplementary_high_priority_review"


def make_gap_rows(credible_rows, formatted_rows):
    formatted_ids = {feature_key(row) for row in formatted_rows if feature_key(row)}
    formatted_names = {normalized_name(row) for row in formatted_rows if normalized_name(row)}
    gap = []
    for row in credible_rows:
        key = feature_key(row)
        if key and key in formatted_ids:
            continue
        reason = excluded_reason(row, formatted_names)
        gap.append(
            {
                "feature_id": key,
                "rt_min": first_value(row, ["rt_min", "rt", "RT"]),
                "precursor_mz": first_value(row, ["precursor_mz", "feature_mz", "mz", "ms"]),
                "polarity": first_value(row, ["polarity"]),
                "conservative_identification": first_value(
                    row, ["conservative_identification", "identification", "best_library_compound", "annotation"]
                ),
                "possible_exact_annotation": first_value(row, ["possible_exact_annotation", "best_library_compound"]),
                "source_layer": first_value(row, ["source_layer", "reporting_bucket", "bucket"]) or "credible_candidate",
                "evidence_summary": first_value(row, ["evidence_chain", "evidence_summary", "evidence_level"]),
                "mass_error_ppm": first_value(row, ["mass_error_ppm", "error", "ppm"]),
                "cosine": first_value(row, ["cosine", "score"]),
                "shared_fragments": first_value(row, ["shared_bins", "shared_fragments", "shared"]),
                "top_ms2_fragments": first_value(row, ["top_ms2_fragments", "ms2", "MS2"]),
                "current_bucket": first_value(row, ["reporting_bucket", "bucket"]),
                "formatted_table_inclusion": "no",
                "excluded_reason": reason,
                "rescue_condition": rescue_condition(reason),
                "suggested_destination": suggested_destination(reason),
                "manual_or_reference_match": "",
                "notes": "",
            }
        )
    return gap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formatted-table", required=True)
    parser.add_argument("--plant-plausible")
    parser.add_argument("--review-table")
    parser.add_argument("--raw-features")
    parser.add_argument("--rule-candidates")
    parser.add_argument("--library-matches")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    formatted = read_csv(args.formatted_table)
    plant = read_csv(args.plant_plausible)
    review = read_csv(args.review_table)
    raw = read_csv(args.raw_features)
    rules = read_csv(args.rule_candidates)
    library = read_csv(args.library_matches)
    credible = plant + review

    ladder = [
        {"layer": "raw_feature_universe", "count": len(raw), "non_redundant_annotations": ""},
        {"layer": "rule_annotation_layer", "count": len(rules), "non_redundant_annotations": count_nonredundant(rules)},
        {"layer": "public_library_match_rows_or_features", "count": len(library), "non_redundant_annotations": count_nonredundant(library)},
        {"layer": "plant_plausible_library_supported", "count": len(plant), "non_redundant_annotations": count_nonredundant(plant)},
        {"layer": "supplementary_or_review_candidates", "count": len(review), "non_redundant_annotations": count_nonredundant(review)},
        {"layer": "formatted_table_peak_rows", "count": len(formatted), "non_redundant_annotations": count_nonredundant(formatted)},
    ]

    gap_rows = make_gap_rows(credible, formatted)
    out_dir = Path(args.out_dir)
    write_csv(
        out_dir / "candidate_count_ladder.csv",
        ladder,
        ["layer", "count", "non_redundant_annotations"],
    )
    write_csv(
        out_dir / "curation_gap_audit.csv",
        gap_rows,
        [
            "feature_id",
            "rt_min",
            "precursor_mz",
            "polarity",
            "conservative_identification",
            "possible_exact_annotation",
            "source_layer",
            "evidence_summary",
            "mass_error_ppm",
            "cosine",
            "shared_fragments",
            "top_ms2_fragments",
            "current_bucket",
            "formatted_table_inclusion",
            "excluded_reason",
            "rescue_condition",
            "suggested_destination",
            "manual_or_reference_match",
            "notes",
        ],
    )
    summary = {
        "formatted_table_peak_rows": len(formatted),
        "formatted_table_non_redundant_annotations": count_nonredundant(formatted),
        "credible_candidates_outside_formatted_table": len(gap_rows),
        "count_ladder": ladder,
    }
    (out_dir / "candidate_count_ladder_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
