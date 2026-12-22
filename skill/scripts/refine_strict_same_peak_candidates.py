#!/usr/bin/env python3
"""Refine strict MS1/MS2 same-peak candidates into manuscript-readiness tiers.

This script is intentionally candidate-level and conservative. A strict same-peak
MS1/MS2 link proves that the spectrum belongs to the chromatographic feature,
but it does not prove the exact compound name. This script adds exact-name,
top-fragment, public-library, SIRIUS/formula, literature-target, and peak-review
checks before assigning manuscript-readiness tiers.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any


ANTHOCYANIN_DIAGNOSTICS = [271.061, 287.055, 301.071, 303.050, 317.066, 331.081]
NAME_DIAGNOSTIC_RULES = {
    "pelargonidin": 271.061,
    "cyanidin": 287.055,
    "peonidin": 301.071,
    "delphinidin": 303.050,
    "petunidin": 317.066,
    "malvidin": 331.081,
}


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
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
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if row.get(name) not in ("", None):
            return str(row[name])
        key = lower.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key])
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() in {"", "-", "NA", "nan", "None"}:
            return None
        return float(str(value).strip().split()[0])
    except Exception:
        return None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def norm_name(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"\b(pr|pt|pb|bml|na|ce|tue)\d+\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def is_generic_name(name: str) -> bool:
    text = norm_name(name)
    return (not text) or "feature" in text or "glycoside feature" in text or text in {"unknown", "na"}


def named_aglycone(name: str) -> str:
    text = norm_name(name)
    for key in NAME_DIAGNOSTIC_RULES:
        if key in text:
            return key
    return ""


def name_agrees_with_library(original_name: str, library_name: str) -> bool:
    if not library_name:
        return False
    if is_generic_name(original_name):
        return True
    original_key = named_aglycone(original_name)
    library_text = norm_name(library_name)
    if original_key:
        return original_key in library_text
    original_tokens = {token for token in norm_name(original_name).split() if len(token) >= 5}
    library_tokens = set(library_text.split())
    return bool(original_tokens & library_tokens)


def diagnostic_agrees_with_name(name: str, fragments: list[tuple[float, float]], tolerance: float) -> bool:
    key = named_aglycone(name)
    if not key:
        return True
    expected = NAME_DIAGNOSTIC_RULES[key]
    return any(abs(mz - expected) <= tolerance for mz, _ in fragments)


def parse_top_fragments(text: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for part in re.split(r"[;,]\s*", text or ""):
        if not part.strip():
            continue
        if ":" in part:
            mz_text, intensity_text = part.split(":", 1)
            mz = to_float(mz_text)
            intensity = to_float(intensity_text)
        else:
            mz = to_float(part)
            intensity = 0.0
        if mz is not None:
            out.append((mz, intensity or 0.0))
    return sorted(out, key=lambda item: item[1], reverse=True)


def diagnostic_hits(fragments: list[tuple[float, float]], tolerance: float) -> list[str]:
    hits: list[str] = []
    for mz, _intensity in fragments:
        for target in ANTHOCYANIN_DIAGNOSTICS:
            if abs(mz - target) <= tolerance:
                hits.append(f"{mz:.4f}~{target:.4f}")
    return sorted(set(hits))


def target_diagnostic_hit_values(row: dict[str, str] | None) -> list[str]:
    if not row:
        return []
    text = first(row, ["diagnostic_hits", "target_diagnostic_hits", "best_diagnostic_hits"])
    values: list[str] = []
    for part in re.split(r"[;,]\s*", text or ""):
        clean = part.strip()
        if not clean:
            continue
        values.append(clean)
    return sorted(set(values))


def best_mz_rt_match(
    rows: list[dict[str, str]],
    candidate_mz: float,
    candidate_rt: float,
    mz_names: list[str],
    rt_names: list[str],
    ppm: float,
    rt_tol: float,
) -> tuple[dict[str, str] | None, float | None, float | None]:
    matches: list[tuple[float, dict[str, str], float, float]] = []
    for row in rows:
        mz = to_float(first(row, mz_names))
        rt = to_float(first(row, rt_names))
        if mz is None:
            continue
        err = ppm_error(mz, candidate_mz)
        if abs(err) > ppm:
            continue
        rt_delta = abs(rt - candidate_rt) if rt is not None else 999.0
        if rt is not None and rt_delta > rt_tol:
            continue
        score = abs(err) / 10.0 + min(rt_delta, 1.0)
        matches.append((score, row, err, rt_delta if rt is not None else math.nan))
    if not matches:
        return None, None, None
    matches.sort(key=lambda item: item[0])
    return matches[0][1], matches[0][2], matches[0][3]


def best_library_match(
    rows: list[dict[str, str]],
    candidate_mz: float,
    candidate_rt: float,
    ppm: float,
    rt_tol: float,
) -> tuple[dict[str, str] | None, float | None, float | None]:
    candidates: list[tuple[float, dict[str, str], float, float]] = []
    for row in rows:
        mz = to_float(first(row, ["feature_mz", "library_mz", "mz", "precursor_mz"]))
        rt = to_float(first(row, ["rt_min", "feature_rt", "rt"]))
        if mz is None:
            continue
        err = ppm_error(mz, candidate_mz)
        if abs(err) > ppm:
            continue
        rt_delta = abs(rt - candidate_rt) if rt is not None else 999.0
        if rt is not None and rt_delta > rt_tol:
            continue
        cosine = to_float(first(row, ["cosine", "score", "similarity"])) or 0.0
        shared = to_float(first(row, ["shared_bins", "shared_peaks", "shared"])) or 0.0
        score = -cosine - shared / 100.0 + abs(err) / 100.0 + min(rt_delta, 1.0)
        candidates.append((score, row, err, rt_delta if rt is not None else math.nan))
    if not candidates:
        return None, None, None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1], candidates[0][2], candidates[0][3]


def index_rows_by_first_value(rows: list[dict[str, str]], keys: list[str]) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for row in rows:
        for key in keys:
            value = first(row, [key]).strip()
            if value and value not in index:
                index[value] = row
    return index


def match_by_feature_id(row: dict[str, str], index: dict[str, dict[str, str]]) -> dict[str, str] | None:
    for key in ["best_feature_id", "candidate_peak_id", "feature_id"]:
        value = first(row, [key]).strip()
        if value and value in index:
            return index[value]
    return None


def classify_peak_status(peak_row: dict[str, str] | None) -> tuple[str, str]:
    if not peak_row:
        return "peak_review_missing", "no candidate-level EIC/PeakView/feature peak row matched"
    status = first(peak_row, ["peak_evidence_status", "eic_status_audit"])
    flags = first(peak_row, ["peak_evidence_flags"])
    snr = to_float(first(peak_row, ["eic_local_signal_to_noise_audit", "local_signal_to_noise"]))
    neighbor = to_float(first(peak_row, ["eic_neighbor_dominance_ratio_audit", "neighbor_dominance_ratio"]))
    text = f"{status};{flags}".lower()
    if "fail" in text or "neighbor_dominates" in text or (neighbor is not None and neighbor > 2):
        return "peak_review_fail_or_coelution", f"{status};{flags}"
    if status.lower() in {"peak_evidence_pass", "eic_pass_main", "pass"}:
        return "peak_review_usable_needs_manual", f"{status};{flags}"
    if "usable" in text and (snr is None or snr >= 3):
        return "peak_review_usable_needs_manual", f"{status};{flags}"
    return "peak_review_low_or_missing_shape", f"{status};{flags}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Refine strict same-peak candidates into manuscript-readiness tiers.")
    parser.add_argument("--same-peak-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--library-matches", type=Path)
    parser.add_argument("--sirius-formulas", type=Path)
    parser.add_argument("--literature-target-audit", type=Path)
    parser.add_argument("--peak-evidence", type=Path)
    parser.add_argument("--targeted-peak-evidence", type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.25)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.06)
    args = parser.parse_args()

    same_peak_rows = [
        row for row in read_csv(args.same_peak_audit)
        if first(row, ["same_peak_status"]) == "strict_ms1_ms2_same_peak_pass"
    ]
    library_rows = read_csv(args.library_matches)
    sirius_rows = read_csv(args.sirius_formulas)
    literature_rows = read_csv(args.literature_target_audit)
    peak_rows = read_csv(args.peak_evidence)
    targeted_peak_rows = read_csv(args.targeted_peak_evidence)
    peak_by_feature_id = index_rows_by_first_value(peak_rows, ["feature_id", "feature_id_audit"])
    targeted_peak_by_feature_id = index_rows_by_first_value(targeted_peak_rows, ["feature_id", "feature_id_audit"])

    refined: list[dict[str, Any]] = []
    for row in same_peak_rows:
        mz = to_float(first(row, ["candidate_mz", "precursor_mz"]))
        rt = to_float(first(row, ["candidate_rt_min", "rt_min"]))
        if mz is None or rt is None:
            continue
        annotation = first(row, ["annotation", "candidate_annotations"])
        fragments = parse_top_fragments(first(row, ["top_ms2_fragments"]))
        top3 = "; ".join(f"{frag_mz:.4f}" for frag_mz, _ in fragments[:3])
        diag = diagnostic_hits(fragments, args.fragment_tolerance_da)

        lib, lib_ppm, lib_rt = best_library_match(library_rows, mz, rt, args.ppm, args.rt_tolerance_min)
        lib_name = first(lib or {}, ["library_compound", "existing_annotation", "name", "compound_name"])
        lib_cosine = to_float(first(lib or {}, ["cosine", "score", "similarity"])) or 0.0
        lib_shared = int(to_float(first(lib or {}, ["shared_bins", "shared_peaks", "shared"])) or 0)
        library_name_agreement = name_agrees_with_library(annotation, lib_name)
        strong_library = bool(lib and lib_cosine >= 0.90 and lib_shared >= 5 and library_name_agreement)
        library_conflict = bool(lib and lib_cosine >= 0.90 and lib_shared >= 5 and not library_name_agreement)
        annotation_fragment_agreement = diagnostic_agrees_with_name(annotation, fragments, args.fragment_tolerance_da)

        lit, lit_ppm, lit_rt = best_mz_rt_match(
            literature_rows,
            mz,
            rt,
            ["best_mz", "target_mz"],
            ["best_rt_min", "target_rt_min"],
            args.ppm,
            args.rt_tolerance_min,
        )
        lit_call = first(lit or {}, ["target_backsearch_call"])
        lit_name = first(lit or {}, ["compound", "best_feature_name"])
        lit_diagnostic_hits = target_diagnostic_hit_values(lit)
        lit_strong_calls = {
            "target_found_raw_exact",
            "target_same_family_unresolved",
            "target_raw_found_diagnostic_ms2_name_unresolved",
        }
        lit_review_calls = {
            "target_found_rt_shift_review",
            "target_ms1_ms2_without_diagnostic",
            "target_same_mz_name_conflict",
            "target_ms1_only_no_diagnostic_ms2",
        }
        lit_supported = bool(lit and lit_call in lit_strong_calls)
        lit_review_supported = bool(lit and lit_call in lit_review_calls)
        lit_diagnostic_supported = bool(lit_supported and lit_diagnostic_hits)

        sirius, sirius_ppm, sirius_rt = best_mz_rt_match(
            sirius_rows,
            mz,
            rt,
            ["ionMass"],
            ["retentionTimeInMinutes"],
            args.ppm,
            args.rt_tolerance_min,
        )
        sirius_formula = first(sirius or {}, ["molecularFormula"])
        sirius_supported = bool(sirius and sirius_formula)

        peak = match_by_feature_id(row, peak_by_feature_id)
        if peak is None:
            peak, _peak_ppm, _peak_rt = best_mz_rt_match(
                peak_rows,
                mz,
                rt,
                ["mz", "audit_mz", "linked_mgf_precursor_mz"],
                ["rt_min", "audit_rt_min", "linked_mgf_rt_min"],
                args.ppm,
                args.rt_tolerance_min,
            )
        targeted_peak = match_by_feature_id(row, targeted_peak_by_feature_id)
        if targeted_peak is None:
            targeted_peak, _tp_ppm, _tp_rt = best_mz_rt_match(
                targeted_peak_rows,
                mz,
                rt,
                ["mz", "audit_mz", "source_precursor_mz"],
                ["rt_min", "audit_rt_min"],
                args.ppm,
                args.rt_tolerance_min,
            )
        peak_status, peak_note = classify_peak_status(targeted_peak or peak)

        exact_name = ""
        name_source = ""
        if strong_library and lib_name:
            exact_name = lib_name
            name_source = "public_msms_library"
        elif diag:
            aglycone = named_aglycone(annotation)
            exact_name = f"{aglycone} family / isomer" if aglycone else "diagnostic compound class candidate"
            name_source = "diagnostic_class_rule"

        evidence_flags: list[str] = ["strict_ms1_ms2_same_peak"]
        if diag:
            evidence_flags.append("diagnostic_top_fragments")
        if strong_library:
            evidence_flags.append("strong_public_library")
        if library_conflict:
            evidence_flags.append("library_name_conflict")
        if lit_supported:
            evidence_flags.append("literature_target_review_prior_only")
        if lit_diagnostic_supported:
            evidence_flags.append("literature_target_fragments_not_identity_promotion")
        if lit_review_supported:
            evidence_flags.append("literature_target_review_only_support")
        if sirius_supported:
            evidence_flags.append("sirius_formula_support")
        if peak_status.startswith("peak_review_usable"):
            evidence_flags.append("usable_peak_review")

        blockers: list[str] = []
        if not exact_name:
            blockers.append("no_specific_compound_name")
        if name_source == "diagnostic_class_rule":
            blockers.append("diagnostic_fragments_support_class_not_exact_name")
        if not diag and not strong_library:
            blockers.append("top_fragments_not_diagnostic_enough")
        if not annotation_fragment_agreement:
            blockers.append("top_fragments_conflict_with_original_annotation")
        if library_conflict:
            blockers.append("strong_library_name_conflicts_with_candidate")
        if peak_status != "peak_review_usable_needs_manual":
            blockers.append(peak_status)
        if lit_supported:
            blockers.append("literature_prior_not_independent_identity_evidence")
        if not strong_library and not sirius_supported:
            blockers.append("no_external_identity_support")

        if exact_name and strong_library and diag and annotation_fragment_agreement and peak_status == "peak_review_usable_needs_manual":
            tier = "manuscript_main_tentative_candidate"
        elif name_source == "diagnostic_class_rule":
            tier = "supplementary_class_level_review"
        elif exact_name and (strong_library or diag):
            tier = "high_priority_manual_or_peakview_review"
        elif diag:
            tier = "supplementary_class_level_review"
        else:
            tier = "do_not_report_yet"

        refined.append(
            {
                "candidate_peak_id": first(row, ["candidate_peak_id"]),
                "rt_min": f"{rt:.5f}",
                "precursor_mz": f"{mz:.6f}",
                "original_annotation": annotation,
                "refined_compound_name": exact_name,
                "name_source": name_source,
                "top3_ms2_fragments": top3,
                "diagnostic_fragment_hits": ";".join(diag),
                "literature_target_diagnostic_hits": ";".join(lit_diagnostic_hits),
                "library_match_name": lib_name,
                "library_cosine": f"{lib_cosine:.3f}" if lib else "",
                "library_shared_bins": lib_shared if lib else "",
                "library_ppm_error": "" if lib_ppm is None else f"{lib_ppm:.2f}",
                "library_rt_delta_min": "" if lib_rt is None or math.isnan(lib_rt) else f"{lib_rt:.4f}",
                "library_name_agreement": "yes" if library_name_agreement else "no",
                "literature_target_name": lit_name,
                "literature_call": lit_call,
                "literature_ppm_error": "" if lit_ppm is None else f"{lit_ppm:.2f}",
                "sirius_formula": sirius_formula,
                "sirius_ppm_error": "" if sirius_ppm is None else f"{sirius_ppm:.2f}",
                "peak_review_status": peak_status,
                "peak_review_note": peak_note,
                "evidence_flags": ";".join(evidence_flags),
                "blockers": ";".join(dict.fromkeys(blockers)),
                "manuscript_tier": tier,
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / "strict_same_peak_70_refined_manuscript_readiness.csv"
    write_csv(out_csv, refined)

    counts: dict[str, int] = {}
    for row in refined:
        tier = str(row["manuscript_tier"])
        counts[tier] = counts.get(tier, 0) + 1
    summary = {
        "strict_same_peak_input_rows": len(same_peak_rows),
        "refined_rows": len(refined),
        "tier_counts": counts,
        "rule": "Tentative manuscript-main candidates require strict same-peak MS1/MS2, a specific name, diagnostic top-fragment support, strong public library support, and usable peak review. No Level 1 claim is allowed without standards.",
        "outputs": {"refined_table": str(out_csv)},
    }
    write_csv(
        args.out_dir / "strict_same_peak_70_refined_count_summary.csv",
        [{"metric": key, "count": value} for key, value in counts.items()],
    )
    (args.out_dir / "strict_same_peak_70_refined_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
