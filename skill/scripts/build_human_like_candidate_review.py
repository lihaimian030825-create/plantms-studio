#!/usr/bin/env python3
"""Build human-like LC-MS/MS candidate review cards and conservative calls.

This layer is for datasets without standards, blanks, or QC. It does not
pretend those evidence layers exist; it separates peak reality and conservative
annotation from Level-1 confirmation and background-clean claims.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any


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
    if not fields:
        fields = ["status", "note"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, Any], names: list[str]) -> str:
    lowered = {str(key).lower().strip(): key for key in row}
    for name in names:
        value = row.get(name)
        if value not in ("", None):
            return str(value).strip()
        key = lowered.get(name.lower())
        if key is not None and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def as_float(value: str) -> float:
    try:
        if value in ("", "-", "NA", "None", "nan"):
            return math.nan
        return float(str(value).strip().split()[0])
    except Exception:
        return math.nan


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def feature_id(row: dict[str, Any], index: int = 0) -> str:
    return first(row, ["feature_id", "candidate_peak_id", "best_feature_id", "id", "target_id"]) or f"row_{index + 1:05d}"


def mz_value(row: dict[str, Any]) -> str:
    return first(row, ["precursor_mz", "mz", "candidate_mz", "best_feature_mz", "feature_mz", "target_mz"])


def rt_value(row: dict[str, Any]) -> str:
    return first(row, ["rt_min", "candidate_rt_min", "best_feature_rt_min", "feature_rt", "peakview_rt_min"])


def candidate_name(row: dict[str, Any]) -> str:
    return first(
        row,
        [
            "refined_compound_name",
            "assigned_conservative_name",
            "conservative_name",
            "conservative_identification",
            "annotation",
            "candidate_annotations",
            "candidate_name",
            "initial_annotation",
            "name",
        ],
    )


def family_name(name: str) -> str:
    text = norm(name)
    text = re.sub(r"\b[345]\s*[- ]?\s*o\s*[- ]?", "", text)
    text = re.sub(r"\b[345]\s*[- ]?", "", text)
    text = re.sub(r"\b(position|positional)\s+unresolved\b", "", text)
    text = re.sub(r"\b(isomer|isomers)\b", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return name
    if any(token in text for token in ["hexoside", "glucoside", "rutinoside", "pentoside", "glycoside"]):
        return re.sub(r"\b(hexoside|glucoside|rutinoside|pentoside)\b", "glycoside", text)
    return text


def index_by_feature(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for i, row in enumerate(rows):
        key = norm(feature_id(row, i))
        if key and key not in out:
            out[key] = row
    return out


def merge_support(base: dict[str, Any], support: dict[str, dict[str, str]], prefix: str) -> dict[str, Any]:
    row = dict(base)
    key = norm(feature_id(base))
    found = support.get(key)
    if not found:
        return row
    for field, value in found.items():
        if value not in ("", None) and field not in row:
            row[f"{prefix}_{field}"] = value
    return row


def status_text(row: dict[str, Any], names: list[str]) -> str:
    return norm(" ".join(first(row, [name]) for name in names))


def evaluate_peak(row: dict[str, Any]) -> tuple[str, list[str]]:
    flags: list[str] = []
    text = status_text(
        row,
        [
            "peak_evidence_status",
            "eic_peak_status",
            "local_peak_status",
            "eic_local_peak_status",
            "peak_link_status",
            "human_peak_reality_status",
        ],
    )
    if any(token in text for token in ["fail", "no_peak", "flat", "noise_only"]):
        flags.append("peak_not_real_or_not_at_target_rt")
        return "fail", flags
    if any(token in text for token in ["pass", "usable", "eic_extracted", "local_peak_pass"]):
        snr = as_float(first(row, ["local_signal_to_noise", "eic_snr", "eic_local_signal_to_noise_audit"]))
        neighbor = as_float(first(row, ["neighbor_dominance_ratio", "eic_neighbor_dominance_ratio", "eic_neighbor_dominance_ratio_audit"]))
        if not math.isnan(snr) and snr < 3:
            flags.append("low_snr")
            return "review", flags
        if not math.isnan(neighbor) and neighbor >= 2:
            flags.append("neighbor_peak_dominates")
            return "review", flags
        return "pass", flags
    flags.append("peak_evidence_missing_or_review")
    return "review", flags


def evaluate_same_peak(row: dict[str, Any]) -> tuple[str, list[str]]:
    flags: list[str] = []
    text = status_text(
        row,
        [
            "same_peak_status",
            "mgf_link_status",
            "feature_mgf_link_status",
            "samepeak_same_peak_status",
            "samepeak_mgf_link_status",
        ],
    )
    if "strict_ms1_ms2_same_peak_pass" in text or "linked_ms2" in text:
        return "pass", flags
    if any(token in text for token in ["weak", "ambiguous", "review"]):
        flags.append("ms1_ms2_link_weak_or_ambiguous")
        return "review", flags
    flags.append("ms1_ms2_same_peak_not_proven")
    return "review", flags


def evaluate_name(row: dict[str, Any], standards_available: bool, rt_anchor_available: bool) -> tuple[str, str, list[str]]:
    flags: list[str] = []
    name = candidate_name(row)
    if not name:
        return "feature_only", "unknown feature", ["name_missing"]
    lower = norm(name)
    unknown_tokens = (
        "unknown",
        "unidentified",
        "feature only",
        "ms2-linked chromatographic feature",
        "broad family",
        "未知",
        "未鉴定",
    )
    if any(token in lower for token in unknown_tokens):
        return "feature_only", "unknown feature", ["specific_name_missing"]
    decision_source = norm(first(row, ["identity_decision_source", "name_source", "identity_name_source"]))
    target_only_sources = {
        "target_review_only",
        "single_fragment_class_rule",
        "diagnostic_family_rule",
        "literature",
        "manual_target",
        "historical_target",
    }
    if decision_source in target_only_sources:
        flags.append("target_or_literature_prior_not_independent_identity_evidence")
        if decision_source == "single_fragment_class_rule":
            flags.append("single_fragment_supports_class_only")
        return "family_or_isomer", family_name(name) + " / candidate family", flags
    unresolved_tokens = ["isomer", "unresolved", "hexoside", "glucoside", "rutinoside", "pentoside", "glycoside"]
    exact_position_tokens = ["3-o-", "4-o-", "5-o-", "3 o ", "4 o ", "5 o ", "3-", "4-", "5-"]
    if not standards_available:
        flags.append("no_level1_without_standard")
    if any(token in lower for token in exact_position_tokens) and not (standards_available or rt_anchor_available):
        flags.append("exact_position_without_rt_anchor")
        return "family_or_isomer", family_name(name) + " isomer", flags
    if any(token in lower for token in unresolved_tokens):
        flags.append("isomer_or_glycoside_position_unresolved")
        return "family_or_isomer", family_name(name) + " / isomer", flags
    return "tentative_compound", name, flags


def evaluate_historical_target_evidence(row: dict[str, Any]) -> tuple[bool, list[str]]:
    flags: list[str] = []
    evidence_text = status_text(
        row,
        [
            "screening_evidence",
            "literature_call",
            "same_peak_reason",
            "historical_target_call",
            "manual_target_call",
        ],
    )
    if not any(token in evidence_text for token in ["manual_target_backsearch", "independent_full_raw_target_rescue", "historical"]):
        return False, flags
    strong_calls = {
        "target_found_raw_exact",
        "target_same_family_unresolved",
        "target_raw_found_diagnostic_ms2_name_unresolved",
    }
    if not any(call in evidence_text for call in strong_calls):
        flags.append("historical_target_not_raw_diagnostic_supported")
        return False, flags
    ppm = abs(as_float(first(row, ["feature_ppm", "ppm_error", "raw_ppm_error"])))
    if math.isnan(ppm) or ppm > 10:
        flags.append("historical_target_ppm_not_strict")
        return False, flags
    rt_delta = abs(as_float(first(row, ["feature_rt_delta_min", "rt_delta_min", "raw_rt_delta_min"])))
    if not math.isnan(rt_delta) and rt_delta > 0.25:
        flags.append("historical_target_rt_shift_review")
        return False, flags
    fragments = first(row, ["diagnostic_fragment_hits", "top_ms2_fragments", "historical_target_diagnostic_hits"])
    if not fragments:
        flags.append("historical_target_diagnostic_fragments_missing")
        return False, flags
    flags.append("historical_target_ms1_rt_ms2_review_support")
    flags.append("historical_target_prior_not_identity_promotion")
    return False, flags


def decide(row: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    peak_status, peak_flags = evaluate_peak(row)
    same_peak_status, same_peak_flags = evaluate_same_peak(row)
    name_level, conservative_name, name_flags = evaluate_name(row, args.standards_available, args.rt_anchor_available)
    _historical_name_supported, historical_flags = evaluate_historical_target_evidence(row)
    if "historical_target_prior_not_identity_promotion" in historical_flags and name_level != "feature_only":
        name_level = "family_or_isomer"
        conservative_name = family_name(candidate_name(row)) + " / target candidate family"
    risk_text = status_text(row, ["risk_flags", "coelution_status", "isomer_status", "fragment_logic_status"])
    flags = peak_flags + same_peak_flags + name_flags + historical_flags
    if any(token in risk_text for token in ["coelution", "neighbor", "weak", "ambiguous", "same_mz_multi_rt"]):
        flags.append("coelution_or_isomer_review")
    if not args.blank_qc_available:
        flags.append("no_background_clean_claim_without_blank_qc")
    if not args.standards_available:
        flags.append("no_confirmed_identity_without_standard")

    if peak_status == "fail":
        call = "do_not_report_no_real_peak"
        reporting = "do_not_report"
    elif same_peak_status != "pass":
        call = "review_real_peak_ms2_link_not_strict"
        reporting = "supplementary_review"
    elif name_level == "feature_only":
        call = "real_feature_unknown_or_formula_only"
        reporting = "supplementary_review"
    elif "coelution_or_isomer_review" in flags or name_level == "family_or_isomer":
        call = "credible_real_peak_conservative_family_or_isomer"
        reporting = "supplementary_review"
    else:
        call = "credible_real_peak_tentative_annotation"
        reporting = "supplementary_review" if not args.blank_qc_available else first(row, ["final_reporting_category"]) or "supplementary_review"

    return {
        "human_like_call": call,
        "human_like_reporting_category": reporting,
        "human_like_peak_status": peak_status,
        "human_like_same_peak_status": same_peak_status,
        "human_like_name_level": name_level,
        "human_like_conservative_name": conservative_name,
        "human_like_limitations": ";".join(sorted(set(flags))),
    }


def card_text(row: dict[str, Any]) -> str:
    fields = [
        ("Feature", first(row, ["feature_id", "candidate_peak_id", "best_feature_id"])),
        ("RT min", rt_value(row)),
        ("Precursor m/z", mz_value(row)),
        ("Original name", candidate_name(row)),
        ("Conservative call", first(row, ["human_like_conservative_name"])),
        ("Human-like call", first(row, ["human_like_call"])),
        ("Peak status", first(row, ["human_like_peak_status"])),
        ("MS1-MS2 status", first(row, ["human_like_same_peak_status"])),
        ("Name level", first(row, ["human_like_name_level"])),
        ("Top fragments", first(row, ["top_ms2_fragments", "top3_ms2_fragments", "diagnostic_fragment_hits"])),
        ("Limitations", first(row, ["human_like_limitations"])),
        ("EIC image", first(row, ["eic_image", "eic_image_path"])),
    ]
    lines = ["# Candidate Review Card", ""]
    for label, value in fields:
        lines.append(f"- {label}: {value or '-'}")
    lines.append("")
    lines.append("Decision rule: no Level 1 identity without standards; no background-clean claim without blank/QC.")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build human-like candidate review cards and conservative calls.")
    parser.add_argument("--master", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--peak-evidence", type=Path)
    parser.add_argument("--same-peak-audit", type=Path)
    parser.add_argument("--peak-gate", type=Path)
    parser.add_argument("--standards-available", action="store_true")
    parser.add_argument("--blank-qc-available", action="store_true")
    parser.add_argument("--rt-anchor-available", action="store_true")
    parser.add_argument("--max-cards", type=int, default=500)
    args = parser.parse_args()

    master = read_csv(args.master)
    peak_idx = index_by_feature(read_csv(args.peak_evidence))
    same_idx = index_by_feature(read_csv(args.same_peak_audit))
    gate_idx = index_by_feature(read_csv(args.peak_gate))
    cards_dir = args.out_dir / "candidate_cards"
    out_rows: list[dict[str, Any]] = []
    card_index: list[dict[str, Any]] = []

    for i, source in enumerate(master):
        row: dict[str, Any] = dict(source)
        row = merge_support(row, peak_idx, "peak")
        row = merge_support(row, same_idx, "samepeak")
        row = merge_support(row, gate_idx, "peakgate")
        row.update(decide(row, args))
        fid = feature_id(row, i)
        if i < args.max_cards:
            card_path = cards_dir / f"{i + 1:04d}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', fid)[:80]}.md"
            card_path.parent.mkdir(parents=True, exist_ok=True)
            card_path.write_text(card_text(row), encoding="utf-8")
            row["human_like_candidate_card"] = str(card_path)
            card_index.append(
                {
                    "feature_id": fid,
                    "card": str(card_path),
                    "human_like_call": row["human_like_call"],
                    "conservative_name": row["human_like_conservative_name"],
                }
            )
        out_rows.append(row)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    reviewed_csv = args.out_dir / "human_like_reviewed_master.csv"
    decisions_csv = args.out_dir / "human_like_candidate_decisions.csv"
    write_csv(reviewed_csv, out_rows)
    decision_rows = [
        {
            "feature_id": feature_id(row, i),
            "rt_min": rt_value(row),
            "precursor_mz": mz_value(row),
            "original_name": candidate_name(row),
            "human_like_conservative_name": row.get("human_like_conservative_name", ""),
            "human_like_call": row.get("human_like_call", ""),
            "human_like_reporting_category": row.get("human_like_reporting_category", ""),
            "human_like_limitations": row.get("human_like_limitations", ""),
            "human_like_candidate_card": row.get("human_like_candidate_card", ""),
        }
        for i, row in enumerate(out_rows)
    ]
    write_csv(decisions_csv, decision_rows)
    write_csv(args.out_dir / "candidate_card_index.csv", card_index)
    summary = {
        "status": "complete_human_like_candidate_review",
        "input_rows": len(master),
        "reviewed_rows": len(out_rows),
        "cards_written": len(card_index),
        "standards_available": args.standards_available,
        "blank_qc_available": args.blank_qc_available,
        "rt_anchor_available": args.rt_anchor_available,
        "call_counts": dict(Counter(row.get("human_like_call", "") for row in out_rows)),
        "name_level_counts": dict(Counter(row.get("human_like_name_level", "") for row in out_rows)),
        "outputs": {
            "reviewed_master": str(reviewed_csv),
            "candidate_decisions": str(decisions_csv),
            "candidate_card_index": str(args.out_dir / "candidate_card_index.csv"),
            "candidate_cards_dir": str(cards_dir),
        },
    }
    (args.out_dir / "human_like_candidate_review_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
