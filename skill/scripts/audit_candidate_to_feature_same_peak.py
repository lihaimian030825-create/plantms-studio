#!/usr/bin/env python
"""Audit candidate rows against feature-linked MS2 evidence by precursor m/z and RT."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def to_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        value_float = float(text)
    except ValueError:
        return None
    if math.isnan(value_float) or math.isinf(value_float):
        return None
    return value_float


def first_value(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return str(value)
    return ""


def first_float(row: dict[str, str], names: list[str]) -> float | None:
    return to_float(first_value(row, names))


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def classify_match(match: dict[str, object] | None, min_fragments: int) -> tuple[str, str]:
    if not match:
        return (
            "no_feature_match_10ppm_0p20min",
            "candidate_mz_rt_not_found_in_feature_ms2_link_audit_with_default_strict_window",
        )

    row = match["row"]
    assert isinstance(row, dict)
    link_status = str(row.get("mgf_link_status", ""))
    linked_hit = bool(match["linked_hit"])
    feature_hit = bool(match["feature_hit"])
    fragments = to_float(str(row.get("linked_mgf_fragment_count", ""))) or 0.0
    position = str(row.get("ms2_position_in_peak", "")).strip()

    if linked_hit and link_status == "linked_ms2" and fragments >= min_fragments and position in {"", "near_apex"}:
        return "strict_ms1_ms2_same_peak_pass", "candidate_mgf_scan_matches_linked_feature_ms2_by_mz_rt"
    if linked_hit and link_status == "linked_ms2" and position in {"inside_peak_not_apex", "edge"}:
        return "weak_same_peak_review", f"candidate_ms2_is_{position}_not_near_apex"
    if linked_hit and link_status == "weak_ms2_link":
        return "weak_same_peak_review", "candidate_matches_feature_ms2_but_link_is_weak_or_low_fragment"
    if linked_hit and link_status == "ambiguous_ms2_link":
        return "ambiguous_same_peak_review", "candidate_matches_feature_ms2_but_feature_has_ambiguous_ms2_link"
    if feature_hit and link_status == "linked_ms2":
        return (
            "feature_peak_found_but_candidate_ms2_not_exact_linked_scan",
            "feature_mz_rt_matches_candidate_but_linked_mgf_scan_not_confirmed_as_same_candidate",
        )
    return "feature_peak_found_ms2_link_not_strict", "feature_mz_rt_match_exists_but_ms2_link_status_not_strict"


def audit(args: argparse.Namespace) -> tuple[list[dict[str, str]], dict[str, object]]:
    candidates = read_csv(args.candidates)
    feature_links = read_csv(args.feature_ms2_link_audit)
    feature_links_by_id = {
        first_value(row, ["feature_id", "feature_id_audit", "row_id"]): row
        for row in feature_links
        if first_value(row, ["feature_id", "feature_id_audit", "row_id"])
    }
    rows: list[dict[str, str]] = []

    for candidate in candidates:
        candidate_id = first_value(candidate, ["peak_id", "feature_id", "id"])
        candidate_mz = first_float(candidate, ["precursor_mz", "mz", "candidate_mz", "matched_target_mz"])
        candidate_rt = first_float(candidate, ["rt_min", "expected_rt_min", "candidate_rt_min", "RT (min)", "rt"])
        matches: list[dict[str, object]] = []

        if candidate_mz is not None and candidate_rt is not None:
            direct = feature_links_by_id.get(candidate_id)
            search_rows = [direct] if direct is not None else feature_links
            for feature in search_rows:
                feature_mz = first_float(feature, ["feature_mz", "average_mz", "mz", "precursor_mz"])
                feature_rt = first_float(feature, ["feature_rt", "average_rt", "rt_apex_min", "rt_min"])
                linked_mz = first_float(feature, ["linked_mgf_precursor_mz", "ms2_precursor_mz"])
                linked_rt = first_float(feature, ["linked_mgf_rt_min", "ms2_rt_min"])
                if feature_mz is None or feature_rt is None:
                    continue

                feature_ppm = ppm_error(feature_mz, candidate_mz)
                feature_rt_delta = abs(feature_rt - candidate_rt)
                linked_ppm = ppm_error(linked_mz, candidate_mz) if linked_mz is not None else None
                linked_rt_delta = abs(linked_rt - candidate_rt) if linked_rt is not None else None
                feature_hit = abs(feature_ppm) <= args.ppm_tolerance and feature_rt_delta <= args.rt_tolerance_min
                linked_hit = (
                    linked_ppm is not None
                    and linked_rt_delta is not None
                    and abs(linked_ppm) <= args.ppm_tolerance
                    and linked_rt_delta <= args.rt_tolerance_min
                )
                if feature_hit or linked_hit:
                    score = feature_rt_delta + abs(feature_ppm) / 100.0
                    if linked_hit and linked_ppm is not None and linked_rt_delta is not None:
                        score = linked_rt_delta + abs(linked_ppm) / 100.0 - 0.1
                    matches.append(
                        {
                            "row": feature,
                            "feature_ppm": feature_ppm,
                            "feature_rt_delta": feature_rt_delta,
                            "linked_ppm": linked_ppm,
                            "linked_rt_delta": linked_rt_delta,
                            "feature_hit": feature_hit,
                            "linked_hit": linked_hit,
                            "score": score,
                        }
                    )

        best = sorted(matches, key=lambda item: float(item["score"]))[0] if matches else None
        status, reason = classify_match(best, args.min_fragments)
        feature = best["row"] if best else {}
        assert isinstance(feature, dict)

        rows.append(
            {
                "candidate_peak_id": candidate_id,
                "annotation": first_value(candidate, ["annotation", "candidate_annotations", "candidate_name", "compound", "name"]),
                "class": first_value(candidate, ["class", "compound_class"]),
                "candidate_mz": "" if candidate_mz is None else f"{candidate_mz:.6f}",
                "candidate_rt_min": "" if candidate_rt is None else f"{candidate_rt:.5f}",
                "best_feature_id": first_value(feature, ["row_id", "feature_id", "feature_id_audit"]),
                "best_feature_mz": first_value(feature, ["feature_mz", "average_mz", "mz"]),
                "best_feature_rt_min": first_value(feature, ["feature_rt", "average_rt", "rt_apex_min", "rt_min"]),
                "feature_ppm": "" if not best else f"{float(best['feature_ppm']):.3f}",
                "feature_rt_delta_min": "" if not best else f"{float(best['feature_rt_delta']):.4f}",
                "feature_mgf_link_status": feature.get("mgf_link_status", ""),
                "linked_mgf_precursor_mz": feature.get("linked_mgf_precursor_mz", ""),
                "linked_mgf_rt_min": feature.get("linked_mgf_rt_min", ""),
                "linked_candidate_ppm": ""
                if not best or best["linked_ppm"] is None
                else f"{float(best['linked_ppm']):.3f}",
                "linked_candidate_rt_delta_min": ""
                if not best or best["linked_rt_delta"] is None
                else f"{float(best['linked_rt_delta']):.4f}",
                "linked_fragment_count": feature.get("linked_mgf_fragment_count", ""),
                "ms2_position_in_peak": feature.get("ms2_position_in_peak", ""),
                "candidate_match_count_10ppm_0p20min": str(len(matches)),
                "top_ms2_fragments": first_value(candidate, ["top_ms2_fragments", "ms2_fragments", "MS2 (m/z)"]),
                "screening_evidence": first_value(candidate, ["screening_evidence", "evidence", "matched_fragments"]),
                "screening_source": first_value(candidate, ["screening_source", "source"]),
                "eic_local_peak_status": first_value(candidate, ["eic_local_peak_status_audit", "local_peak_status"]),
                "eic_snr": first_value(candidate, ["eic_local_signal_to_noise_audit", "local_signal_to_noise"]),
                "eic_neighbor_dominance_ratio": first_value(
                    candidate, ["eic_neighbor_dominance_ratio_audit", "neighbor_dominance_ratio"]
                ),
                "same_peak_status": status,
                "reason": reason,
            }
        )

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["same_peak_status"]] = counts.get(row["same_peak_status"], 0) + 1
    summary = {
        "candidate_count": len(rows),
        "ppm_tolerance": args.ppm_tolerance,
        "rt_tolerance_min": args.rt_tolerance_min,
        "min_fragments": args.min_fragments,
        "status_counts": counts,
        "strict_same_peak_pass": counts.get("strict_ms1_ms2_same_peak_pass", 0),
        "strict_same_peak_required_for_main": True,
        "main_promotion_allowed_without_strict_same_peak": False,
    }
    return rows, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit candidate-to-feature MS1/MS2 same-peak linkage.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--feature-ms2-link-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm-tolerance", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    parser.add_argument("--min-fragments", type=int, default=4)
    args = parser.parse_args()

    rows, summary = audit(args)
    out_csv = args.out_dir / "candidate_to_feature_ms1_ms2_same_peak_audit.csv"
    fieldnames = list(rows[0].keys()) if rows else [
        "candidate_peak_id",
        "same_peak_status",
        "reason",
    ]
    write_csv(out_csv, rows, fieldnames)
    write_csv(
        args.out_dir / "candidate_to_feature_ms1_ms2_same_peak_summary.csv",
        [{"same_peak_status": key, "count": str(value)} for key, value in sorted(summary["status_counts"].items())],
        ["same_peak_status", "count"],
    )
    (args.out_dir / "candidate_to_feature_ms1_ms2_same_peak_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
