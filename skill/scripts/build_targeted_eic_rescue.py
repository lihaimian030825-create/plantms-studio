#!/usr/bin/env python
"""Build conservative EIC rescue evidence for targets missed by feature detection."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path


RECOVERED_MS2_CALLS = {
    "target_found_raw_exact",
    "target_same_family_unresolved",
    "target_raw_found_diagnostic_ms2_name_unresolved",
    "target_found_rt_shift_review",
    "target_same_mz_name_conflict",
    "target_ms1_ms2_without_diagnostic",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key is not None and str(row.get(key, "")).strip():
            return str(row[key]).strip()
    return ""


def number(value: str) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def target_id(row: dict[str, str], index: int) -> str:
    return first(row, ["target_id", "source_id", "id", "source_row"]) or f"target_{index:04d}"


def target_mz(row: dict[str, str]) -> float | None:
    return number(first(row, ["target_mz", "target_precursor_mz", "precursor_mz", "expected_mz", "mz"]))


def target_rt(row: dict[str, str]) -> float | None:
    return number(first(row, ["target_rt_min", "expected_rt_min", "rt_min", "rt"]))


def target_name(row: dict[str, str]) -> str:
    return first(row, ["compound", "compound_or_family", "name", "target_name", "reference_name"])


def fragment_count(value: str) -> int:
    return sum(1 for token in re.split(r"[;|,]+", value or "") if token.strip())


def match_backsearch(
    rescue: dict[str, str],
    rows: list[dict[str, str]],
    by_id: dict[str, dict[str, str]],
    ppm: float,
    rt_tolerance: float,
) -> dict[str, str]:
    direct = by_id.get(first(rescue, ["target_id"]))
    if direct is not None:
        return direct
    mz = number(first(rescue, ["mz", "precursor_mz"]))
    rt = number(first(rescue, ["expected_rt_min", "rt_min"]))
    matches: list[tuple[float, dict[str, str]]] = []
    for row in rows:
        row_mz = number(first(row, ["target_mz", "target_precursor_mz", "mz"]))
        row_rt = number(first(row, ["target_rt_min", "expected_rt_min", "rt_min"]))
        if mz is None or row_mz is None or abs(ppm_error(row_mz, mz)) > ppm:
            continue
        if rt is not None and row_rt is not None and abs(row_rt - rt) > rt_tolerance:
            continue
        score = abs(ppm_error(row_mz, mz)) + (abs(row_rt - rt) * 10.0 if rt is not None and row_rt is not None else 0.0)
        matches.append((score, row))
    return min(matches, key=lambda item: item[0])[1] if matches else {}


def write_csv(path: Path, rows: list[dict[str, str]], fallback_fields: list[str]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = fallback_fields
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def is_represented(target: dict[str, str], candidates: list[dict[str, str]], ppm: float, rt_tolerance: float) -> bool:
    mz = target_mz(target)
    rt = target_rt(target)
    if mz is None:
        return False
    for candidate in candidates:
        candidate_mz = number(first(candidate, ["precursor_mz", "feature_mz", "mz"]))
        candidate_rt = number(first(candidate, ["rt_min", "feature_rt", "expected_rt_min", "rt"]))
        if candidate_mz is None or abs(ppm_error(candidate_mz, mz)) > ppm:
            continue
        if rt is not None and (candidate_rt is None or abs(candidate_rt - rt) > rt_tolerance):
            continue
        return True
    return False


def build_input(args: argparse.Namespace) -> dict[str, object]:
    targets = read_csv(args.targets)
    candidates = read_csv(args.candidates)
    rows: list[dict[str, str]] = []
    for index, target in enumerate(targets, start=1):
        mz = target_mz(target)
        rt = target_rt(target)
        if mz is None or rt is None or is_represented(target, candidates, args.ppm, args.rt_tolerance_min):
            continue
        tid = target_id(target, index)
        rows.append(
            {
                "feature_id": f"TARGET_EIC_RESCUE_{tid}",
                "target_id": tid,
                "compound": target_name(target),
                "mz": f"{mz:.6f}",
                "expected_rt_min": f"{rt:.5f}",
                "target_diagnostic_fragments": first(target, ["target_diagnostic_fragments", "diagnostic_ms2", "diagnostic_fragments"]),
                "rescue_reason": "target_not_represented_in_peak_first_ms2_linked_candidates",
            }
        )
    write_csv(args.out_dir / "targeted_eic_rescue_input.csv", rows, ["feature_id", "target_id", "compound", "mz", "expected_rt_min"])
    return {"targets": len(targets), "already_represented": len(targets) - len(rows), "rescue_input_rows": len(rows)}


def build_evidence(args: argparse.Namespace) -> dict[str, object]:
    inputs = read_csv(args.rescue_input)
    eic_rows = read_csv(args.eic_audit)
    backsearch_rows = read_csv(args.backsearch_audit)
    eic_by_id = {first(row, ["feature_id"]): row for row in eic_rows}
    backsearch_by_id = {first(row, ["target_id", "source_id", "id"]): row for row in backsearch_rows}
    accepted: list[dict[str, str]] = []
    audit: list[dict[str, str]] = []
    for row in inputs:
        fid = first(row, ["feature_id"])
        tid = first(row, ["target_id"])
        eic = eic_by_id.get(fid, {})
        raw = match_backsearch(row, backsearch_rows, backsearch_by_id, args.ppm, args.rt_tolerance_min)
        local_status = first(eic, ["local_peak_status"])
        eic_status = first(eic, ["eic_status"])
        accepted_eic = eic_status in {"eic_extracted", "review"} and local_status in {
            "local_peak_pass",
            "local_peak_review",
        }
        raw_call = first(raw, ["target_backsearch_call"])
        fragments = first(raw, ["best_top_ms2_fragments"])
        has_linked_ms2 = raw_call in RECOVERED_MS2_CALLS and fragment_count(fragments) >= args.min_ms2_peaks
        if not accepted_eic:
            same_peak_status = "targeted_eic_rescue_rejected"
            reason = f"eic_not_accepted:{eic_status or 'missing'}:{local_status or 'missing'}"
        elif has_linked_ms2:
            same_peak_status = "targeted_eic_ms1_ms2_same_peak_review"
            reason = "targeted_eic_peak_present_and_raw_backsearch_has_review_grade_ms2;not_strict_feature_link"
        else:
            same_peak_status = "targeted_eic_peak_present_ms2_not_linked_review"
            reason = "targeted_eic_peak_present_but_no_same_rt_ms2_link_was_verified"
        evidence_row = {
            **row,
            "precursor_mz": first(row, ["mz"]),
            "rt_min": first(row, ["expected_rt_min"]),
            "initial_annotation": first(row, ["compound"]),
            "top_ms2_fragments": fragments,
            "raw_backsearch_call": raw_call,
            "eic_status": eic_status,
            "eic_local_peak_status": local_status,
            "eic_apex_rt_min": first(eic, ["local_apex_rt_min", "apex_rt_min"]),
            "eic_snr": first(eic, ["local_signal_to_noise"]),
            "same_peak_status": same_peak_status,
            "same_peak_reason": reason,
            "screening_source": "targeted_eic_rescue_after_openms_feature_miss",
            "manuscript_tier": "supplementary_targeted_eic_review" if accepted_eic else "do_not_report_without_more_evidence",
            "main_promotion_allowed": "false",
        }
        audit.append(evidence_row)
        if accepted_eic:
            accepted.append(evidence_row)
    write_csv(args.out_dir / "targeted_eic_rescue_audit.csv", audit, ["feature_id", "same_peak_status", "same_peak_reason"])
    write_csv(args.out_dir / "targeted_eic_rescue_accepted.csv", accepted, ["feature_id", "same_peak_status", "same_peak_reason"])
    counts: dict[str, int] = {}
    for row in audit:
        status = row["same_peak_status"]
        counts[status] = counts.get(status, 0) + 1
    return {"rescue_input_rows": len(inputs), "accepted_review_rows": len(accepted), "rejected_rows": len(audit) - len(accepted), "status_counts": counts}


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare or audit targeted EIC rescue for feature-detection misses.")
    parser.add_argument("--mode", choices=["prepare", "audit"], required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--rescue-input", type=Path)
    parser.add_argument("--eic-audit", type=Path)
    parser.add_argument("--backsearch-audit", type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.25)
    parser.add_argument("--min-ms2-peaks", type=int, default=3)
    args = parser.parse_args()
    required = [args.targets, args.candidates] if args.mode == "prepare" else [args.rescue_input, args.eic_audit, args.backsearch_audit]
    if any(path is None or not path.exists() for path in required):
        raise SystemExit("blocked_missing_targeted_eic_rescue_input")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary = build_input(args) if args.mode == "prepare" else build_evidence(args)
    summary.update({"tool": "build_targeted_eic_rescue.py", "mode": args.mode, "status": "complete"})
    (args.out_dir / f"targeted_eic_rescue_{args.mode}_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
