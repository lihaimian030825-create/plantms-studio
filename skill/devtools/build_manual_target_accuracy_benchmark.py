#!/usr/bin/env python
"""Build a repeatable manual-target accuracy benchmark from current-run evidence."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from annotation_name_utils import family_key, normalize_name


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], columns: list[str]) -> str:
    for column in columns:
        value = str(row.get(column) or "").strip()
        if value:
            return value
    return ""


def to_float(value: str | None) -> float | None:
    try:
        return float(str(value).strip()) if value not in (None, "") else None
    except ValueError:
        return None


def split_masses(value: str) -> list[float]:
    masses: list[float] = []
    for token in re.split(r"[;,|\s]+", value or ""):
        token = token.split(":", 1)[0]
        mass = to_float(token)
        if mass is not None:
            masses.append(mass)
    return masses


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def truth(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "pass", "present"}


def target_values(row: dict[str, str], index: int) -> tuple[str, str, float | None, float | None, list[float]]:
    target_id = first(row, ["target_id", "source_id"]) or f"TARGET_{index + 1:04d}"
    name = first(row, ["compound", "paper_compound", "reference_name", "possible_exact_name", "name"])
    mz = to_float(first(row, ["target_precursor_mz", "target_mz", "precursor_mz", "expected_mz"]))
    rt = to_float(first(row, ["target_rt_min", "target_rt", "rt_min", "reference_rt"]))
    diagnostics = split_masses(first(row, ["diagnostic_ms2", "target_diagnostic_fragments", "diagnostic_fragments", "reference_ms2"]))
    return target_id, name, mz, rt, diagnostics


def feature_values(row: dict[str, str]) -> tuple[float | None, float | None]:
    mz = to_float(first(row, ["precursor_mz", "mz", "feature_mz", "peak_mz"]))
    rt = to_float(first(row, ["rt_apex_min", "rt_min", "feature_rt_apex_min", "feature_rt"]))
    return mz, rt


def best_feature(
    features: list[dict[str, str]], target_mz: float | None, target_rt: float | None, ppm: float, rt_tolerance: float
) -> dict[str, str] | None:
    if target_mz is None:
        return None
    matches: list[tuple[int, float, float, dict[str, str]]] = []
    for row in features:
        mz, rt = feature_values(row)
        if mz is None or abs(ppm_error(mz, target_mz)) > ppm:
            continue
        rt_delta = abs(rt - target_rt) if rt is not None and target_rt is not None else 0.0
        if target_rt is not None and (rt is None or rt_delta > rt_tolerance):
            continue
        shape = first(row, ["peak_shape", "feature_peak_shape"]).lower()
        shape_rank = {"pass": 0, "review": 1, "fail": 2}.get(shape, 1)
        matches.append((shape_rank, rt_delta, abs(ppm_error(mz, target_mz)), row))
    return min(matches, key=lambda item: item[:3])[3] if matches else None


def target_match(row: dict[str, str], target_name: str, target_mz: float | None, target_rt: float | None) -> bool:
    row_name = first(row, ["compound", "target_name", "historical_target_name"])
    if row_name and normalize_name(row_name) == normalize_name(target_name):
        return True
    row_mz = to_float(first(row, ["target_mz", "mz", "precursor_mz", "raw_best_mz"]))
    row_rt = to_float(first(row, ["target_rt_min", "expected_rt_min", "rt_min", "raw_best_rt_min"]))
    return bool(
        target_mz is not None
        and row_mz is not None
        and abs(ppm_error(row_mz, target_mz)) <= 10.0
        and (target_rt is None or (row_rt is not None and abs(row_rt - target_rt) <= 0.35))
    )


def best_named_master(
    master: list[dict[str, str]], feature_id: str, target_name: str, target_mz: float | None, target_rt: float | None
) -> dict[str, str] | None:
    feature_rows = [row for row in master if feature_id and first(row, ["feature_id", "representative_feature_id"]) == feature_id]
    if feature_rows:
        return feature_rows[0]
    matches = [row for row in master if target_match(row, target_name, target_mz, target_rt)]
    return matches[0] if matches else None


def name_evidence(
    row: dict[str, str] | None,
    target_name: str,
    *,
    independent_only: bool = False,
) -> tuple[bool, bool, str]:
    if not row or not target_name:
        return False, False, ""
    if independent_only:
        independence = first(row, ["identity_name_independent_of_target_prior"])
        if independence and independence.lower() != "yes":
            return False, False, ""
        candidate_columns = ["assigned_conservative_name", "library_candidate_name"]
    else:
        candidate_columns = [
            "human_like_conservative_name",
            "assigned_conservative_name",
            "refined_compound_name",
            "initial_annotation",
            "substance_library_name",
            "pubchem_title",
        ]
    candidates = [
        first(row, [column])
        for column in candidate_columns
    ]
    candidates = [value for value in candidates if value and "unknown" not in value.lower()]
    target_normal = normalize_name(target_name)
    exact = next((value for value in candidates if normalize_name(value) == target_normal), "")
    if exact:
        return True, True, exact
    target_family = family_key(target_name)
    family = next((value for value in candidates if target_family and family_key(value) == target_family), "")
    return False, bool(family), family or first(row, ["human_like_conservative_name", "assigned_conservative_name", "refined_compound_name"])


def diagnostic_hits(link: dict[str, str] | None, expected: list[float], tolerance: float) -> int:
    if not link or not expected:
        return 0
    observed = split_masses(first(link, ["top_ms2_fragments", "peak_top_ms2_fragments"]))
    return sum(any(abs(value - target) <= tolerance for value in observed) for target in expected)


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark current-run recovery against manual/senior targets without treating them as ground truth.")
    parser.add_argument("--targets", required=True, type=Path)
    parser.add_argument("--openms-features", required=True, type=Path)
    parser.add_argument("--feature-ms2-link-audit", required=True, type=Path)
    parser.add_argument("--target-backsearch-audit", required=True, type=Path)
    parser.add_argument("--final-master", required=True, type=Path)
    parser.add_argument(
        "--blind-candidates",
        type=Path,
        help="Candidate universe built without the manual target table. Required for non-circular name accuracy.",
    )
    parser.add_argument("--targeted-eic-rescue-audit", type=Path)
    parser.add_argument("--manual-false-negative-audit", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.06)
    args = parser.parse_args()

    targets = read_csv(args.targets)
    features = read_csv(args.openms_features)
    links = read_csv(args.feature_ms2_link_audit)
    backsearch = read_csv(args.target_backsearch_audit)
    rescue = read_csv(args.targeted_eic_rescue_audit)
    master = read_csv(args.final_master)
    blind_candidates = read_csv(args.blind_candidates)
    false_negative = read_csv(args.manual_false_negative_audit)
    links_by_feature = {first(row, ["feature_id", "feature_id_audit"]): row for row in links}
    blind_by_feature = {
        first(row, ["feature_id", "feature_id_audit"]): row
        for row in blind_candidates
        if first(row, ["feature_id", "feature_id_audit"])
    }

    output: list[dict[str, object]] = []
    for index, target in enumerate(targets):
        target_id, name, mz, rt, diagnostics = target_values(target, index)
        feature = best_feature(features, mz, rt, args.ppm, args.rt_tolerance_min)
        feature_id = first(feature or {}, ["feature_id", "feature_id_audit"])
        feature_mz, feature_rt = feature_values(feature or {})
        link = links_by_feature.get(feature_id)
        link_status = first(link or {}, ["mgf_link_status", "feature_mgf_link_status", "peak_mgf_link_status"])
        strict_link = link_status == "linked_ms2" and first(link or {}, ["ms1_ms2_aligned", "peak_ms1_ms2_aligned"]) == "yes"
        hit_count = diagnostic_hits(link, diagnostics, args.fragment_tolerance_da)
        back = next((row for row in backsearch if target_match(row, name, mz, rt)), None)
        back_call = first(back or {}, ["target_backsearch_call", "raw_backsearch_call"])
        rescue_row = next((row for row in rescue if target_match(row, name, mz, rt)), None)
        rescue_status = first(rescue_row or {}, ["same_peak_status"])
        rescue_accepted = rescue_status in {
            "targeted_eic_ms1_ms2_same_peak_review",
            "targeted_eic_peak_present_ms2_not_linked_review",
        }
        eic_status = first(rescue_row or {}, ["eic_local_peak_status", "local_peak_status"])
        master_row = best_named_master(master, feature_id, name, mz, rt)
        blind_row = blind_by_feature.get(feature_id) if blind_candidates else master_row
        exact_name, family_match, reported_name = name_evidence(blind_row, name, independent_only=bool(blind_candidates))
        post_manual_exact, post_manual_family, post_manual_name = name_evidence(master_row, name)
        final_row = next((row for row in false_negative if target_match(row, name, mz, rt)), None)
        final_present = first(final_row or {}, ["final_manual_coverage_call"]) == "manual_target_present_in_final_master" or master_row is not None
        raw_recovered = back_call.startswith("target_") and back_call not in {"target_not_found", "target_not_found_in_rt_window"}
        mgf_only_unverified = raw_recovered and feature is None and not rescue_accepted
        mgf_only_false_positive = mgf_only_unverified and eic_status not in {"", "local_peak_pass", "local_peak_review"}
        strict_recovery = feature is not None and strict_link and (not diagnostics or hit_count > 0)

        if strict_recovery and exact_name:
            benchmark_call = "strict_exact_name_match"
        elif strict_recovery and family_match:
            benchmark_call = "strict_family_match_exact_unresolved"
        elif strict_recovery:
            benchmark_call = "strict_raw_recovery_name_unresolved"
        elif feature is not None and strict_link:
            benchmark_call = "strict_same_peak_diagnostic_fragment_failure"
        elif feature is not None:
            benchmark_call = "openms_peak_ms1_only_or_ambiguous_ms2"
        elif rescue_accepted:
            benchmark_call = "targeted_eic_rescue_not_strict_feature_link"
        elif "rt_shift" in back_call:
            benchmark_call = "raw_rt_shift_review"
        elif "ms1_only" in back_call:
            benchmark_call = "raw_ms1_only"
        elif mgf_only_unverified:
            benchmark_call = "mgf_only_unverified"
        else:
            benchmark_call = "not_recovered"

        output.append(
            {
                "target_id": target_id,
                "compound": name,
                "target_mz": "" if mz is None else f"{mz:.6f}",
                "target_rt_min": "" if rt is None else f"{rt:.4f}",
                "openms_peak_detected": feature is not None,
                "openms_feature_id": feature_id,
                "openms_feature_mz": "" if feature_mz is None else f"{feature_mz:.6f}",
                "openms_feature_rt_min": "" if feature_rt is None else f"{feature_rt:.4f}",
                "openms_peak_shape": first(feature or {}, ["peak_shape"]),
                "openms_detection_pass": first(feature or {}, ["feature_detection_pass"]),
                "feature_ms2_link_status": link_status,
                "strict_same_peak_ms1_ms2": strict_link,
                "diagnostic_fragments_required": len(diagnostics),
                "diagnostic_fragment_hits": hit_count,
                "strict_recovery": strict_recovery,
                "raw_backsearch_call": back_call,
                "targeted_eic_rescue_status": rescue_status,
                "targeted_eic_local_peak_status": eic_status,
                "targeted_eic_rescue": rescue_accepted,
                "reported_name": reported_name,
                "independent_exact_name_match": exact_name,
                "independent_family_match": family_match,
                "post_manual_reported_name": post_manual_name,
                "post_manual_exact_name_visible": post_manual_exact,
                "post_manual_family_visible": post_manual_family,
                "final_master_present": final_present,
                "raw_recovered_missing_from_final": raw_recovered and not final_present,
                "mgf_only_unverified": mgf_only_unverified,
                "mgf_only_false_positive": mgf_only_false_positive,
                "missing_standard": truth(first(master_row or {}, ["missing_standard"])),
                "missing_blank_qc": truth(first(master_row or {}, ["missing_blank_qc"])),
                "missing_dad_pda": truth(first(master_row or {}, ["missing_dad_pda"])),
                "missing_vendor_xic": truth(first(master_row or {}, ["missing_vendor_xic"])),
                "isomer_unresolved": truth(first(master_row or {}, ["isomer_unresolved"])),
                "benchmark_call": benchmark_call,
            }
        )

    counts = Counter(str(row["benchmark_call"]) for row in output)
    summary = {
        "status": "complete_manual_target_benchmark_not_ground_truth",
        "targets_total": len(output),
        "openms_peak_detected": sum(bool(row["openms_peak_detected"]) for row in output),
        "strict_same_peak_ms1_ms2": sum(bool(row["strict_same_peak_ms1_ms2"]) for row in output),
        "strict_recovery_with_diagnostic": sum(bool(row["strict_recovery"]) for row in output),
        "targeted_eic_rescue": sum(bool(row["targeted_eic_rescue"]) for row in output),
        "independent_family_match": sum(bool(row["independent_family_match"]) for row in output),
        "independent_exact_name_match": sum(bool(row["independent_exact_name_match"]) for row in output),
        "post_manual_family_visible": sum(bool(row["post_manual_family_visible"]) for row in output),
        "post_manual_exact_name_visible": sum(bool(row["post_manual_exact_name_visible"]) for row in output),
        "raw_recovered_missing_from_final": sum(bool(row["raw_recovered_missing_from_final"]) for row in output),
        "mgf_only_unverified": sum(bool(row["mgf_only_unverified"]) for row in output),
        "mgf_only_false_positive": sum(bool(row["mgf_only_false_positive"]) for row in output),
        "demotion_evidence_gaps": {
            key: sum(bool(row[key]) for row in output)
            for key in ["missing_standard", "missing_blank_qc", "missing_dad_pda", "missing_vendor_xic", "isomer_unresolved"]
        },
        "benchmark_call_counts": dict(counts),
        "definitions": {
            "openms_peak_detected": f"OpenMS feature within {args.ppm:g} ppm and {args.rt_tolerance_min:g} min of the audit target.",
            "strict_same_peak_ms1_ms2": "OpenMS feature link status is linked_ms2 and ms1_ms2_aligned=yes.",
            "strict_recovery_with_diagnostic": "Strict same-peak link plus at least one supplied diagnostic fragment when diagnostics were supplied.",
            "independent_exact_name_match": "Normalized blind-candidate name equals the audit target name; the manual target table was not an input to that candidate layer.",
            "post_manual_exact_name_visible": "The final merged table visibly carries the manual target name; this is circular display coverage, not independent accuracy.",
            "mgf_only_false_positive": "MGF recovery without an OpenMS peak or accepted targeted-EIC rescue, plus an explicit non-pass/review EIC result.",
        },
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "manual_target_accuracy_benchmark.csv", output)
    (args.out_dir / "manual_target_accuracy_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
