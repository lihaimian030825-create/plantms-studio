#!/usr/bin/env python
"""Audit peak-shape, coelution, MS1-MS2 linkage, and isomer ambiguity risks."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "feature_id",
        "rt_min",
        "mz",
        "candidate_name",
        "current_bucket",
        "peak_link_status",
        "coelution_status",
        "isomer_status",
        "fragment_logic_status",
        "risk_flags",
        "recommended_action",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def get_float(row: dict[str, str], key: str) -> float:
    try:
        return float(row.get(key, "") or "nan")
    except ValueError:
        return math.nan


def first_value(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if row.get(name) not in ("", None):
            return str(row[name])
        key = lower.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key])
    return ""


def first_float(row: dict[str, str], names: list[str]) -> float:
    for name in names:
        value = first_value(row, [name])
        if value:
            try:
                return float(value)
            except ValueError:
                pass
    return math.nan


def current_bucket(row: dict[str, str]) -> str:
    for key in ("peakview_adjusted_bucket", "final_bucket", "latest_skill_bucket"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def candidate_name(row: dict[str, str]) -> str:
    return first_value(
        row,
        [
            "conservative_identification",
            "tentative_identification",
            "target_compound",
            "library_compound",
            "rule_annotation",
            "annotation",
            "candidate_annotations",
            "step6_conservative_name",
        ],
    )


def norm_name(name: str) -> str:
    value = re.sub(r"\b(pr|rp|pb|pt|ce|na|tue|bml)\d+\b", " ", (name or "").lower())
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def rounded_mz(row: dict[str, str], digits: int = 2) -> str:
    mz = first_float(row, ["mz", "candidate_mz", "precursor_mz", "best_feature_mz"])
    if math.isnan(mz):
        return ""
    return f"{mz:.{digits}f}"


def build_isomer_maps(rows: list[dict[str, str]], rt_gap: float) -> tuple[dict[str, str], dict[str, str]]:
    mz_groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    name_groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        name = norm_name(candidate_name(row))
        if name:
            name_groups[name].append(row)
        mz_key = rounded_mz(row)
        if mz_key and current_bucket(row) != "unknown_or_internal_feature":
            mz_groups[mz_key].append(row)

    mz_status: dict[str, str] = {}
    for mz_key, group in mz_groups.items():
        rts = sorted(get_float(row, "rt_min") for row in group if not math.isnan(get_float(row, "rt_min")))
        names = sorted(set(norm_name(candidate_name(row)) for row in group if candidate_name(row)))
        if len(rts) >= 2 and rts[-1] - rts[0] >= rt_gap:
            status = "same_mz_multi_rt_possible_isomers"
            if len(names) >= 2:
                status = "same_mz_multi_rt_name_conflict_possible_isomers"
            for row in group:
                mz_status[row.get("feature_id", "")] = status

    name_status: dict[str, str] = {}
    for name, group in name_groups.items():
        rts = sorted(get_float(row, "rt_min") for row in group if not math.isnan(get_float(row, "rt_min")))
        if len(rts) >= 2 and rts[-1] - rts[0] >= rt_gap:
            for row in group:
                name_status[row.get("feature_id", "")] = "same_name_multi_rt_keep_as_separate_isomers"
    return mz_status, name_status


def main() -> int:
    parser = argparse.ArgumentParser(description="Build coelution/isomer/peak-linkage gate.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--snr-pass", type=float, default=10.0)
    parser.add_argument("--neighbor-max", type=float, default=2.0)
    parser.add_argument("--rt-link-max", type=float, default=0.10)
    parser.add_argument("--isomer-rt-gap", type=float, default=0.20)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    mz_isomer, name_isomer = build_isomer_maps(candidates, args.isomer_rt_gap)
    rows: list[dict[str, Any]] = []

    for row in candidates:
        name = candidate_name(row)
        bucket = current_bucket(row)
        if not name and bucket == "unknown_or_internal_feature":
            continue
        flags: list[str] = []
        snr = first_float(row, ["local_signal_to_noise", "eic_snr"])
        neighbor = first_float(row, ["neighbor_dominance_ratio", "eic_neighbor_dominance_ratio"])
        rt_delta = abs(first_float(row, ["linked_mgf_rt_delta_min", "linked_candidate_rt_delta_min"]))
        mgf_status = first_value(row, ["mgf_link_status", "feature_mgf_link_status", "same_peak_status"]).lower()
        peak_status = (row.get("peak_evidence_status") or "").lower()
        local_peak = first_value(row, ["local_peak_status", "eic_local_peak_status"]).lower()
        surrogate = (row.get("peakview_surrogate_decision") or "").lower()

        if "pass" in peak_status or "auto_peakview_surrogate_pass" in surrogate:
            peak_link = "peak_evidence_pass"
        else:
            peak_link = "peak_evidence_review"
            flags.append("peak_evidence_not_clean_pass")
        if "weak" in mgf_status or "ambiguous" in mgf_status:
            flags.append("ms2_link_weak_or_ambiguous")
        if "no_feature_match" in mgf_status or "not_strict" in mgf_status:
            flags.append("ms2_link_not_strict")
        if not math.isnan(rt_delta) and rt_delta > args.rt_link_max:
            flags.append("ms2_rt_off_apex_or_far_from_feature")
        if "pass" not in local_peak and "auto_peakview_surrogate_pass" not in surrogate:
            flags.append("local_peak_not_pass")

        if not math.isnan(snr) and snr < args.snr_pass:
            flags.append("low_local_snr")
        if not math.isnan(neighbor) and neighbor > args.neighbor_max:
            flags.append("neighbor_peak_dominates")
        if "coelution" in (row.get("peakview_surrogate_reasons") or "").lower():
            flags.append("surrogate_coelution_or_shape_risk")
        if (row.get("peakview_coelution") or "").lower() == "yes":
            flags.append("vendor_coelution_yes")
        if (row.get("peakview_shoulder_or_split") or "").lower() == "yes":
            flags.append("vendor_shoulder_or_split_yes")

        coelution_status = "coelution_low_risk"
        if any(flag in flags for flag in ["neighbor_peak_dominates", "surrogate_coelution_or_shape_risk", "vendor_coelution_yes", "vendor_shoulder_or_split_yes"]):
            coelution_status = "coelution_or_shoulder_review"

        isomer_status = "no_isomer_flag"
        fid = row.get("feature_id", "")
        if fid in mz_isomer and fid in name_isomer:
            isomer_status = f"{mz_isomer[fid]};{name_isomer[fid]}"
        elif fid in mz_isomer:
            isomer_status = mz_isomer[fid]
        elif fid in name_isomer:
            isomer_status = name_isomer[fid]

        fragments = row.get("ms2_fragments") or row.get("target_diagnostic_hits") or row.get("top_ms2_fragments") or row.get("screening_evidence") or ""
        shared = row.get("library_shared_bins") or ""
        try:
            shared_bins = int(float(shared)) if shared else 0
        except ValueError:
            shared_bins = 0
        fragment_logic = "fragment_logic_review"
        if fragments or shared_bins >= 3:
            fragment_logic = "fragment_logic_supported"
        else:
            flags.append("few_or_no_diagnostic_fragments")

        if bucket == "manuscript_main_tentative_limited" and not flags:
            action = "allow_tentative_peak_level_reporting"
        elif bucket == "manuscript_main_tentative_limited" and set(flags).issubset({"few_or_no_diagnostic_fragments"}):
            action = "keep_tentative_but_exact_name_review"
        elif "vendor_coelution_yes" in flags or "neighbor_peak_dominates" in flags or "ms2_link_weak_or_ambiguous" in flags:
            action = "demote_or_report_family_until_manual_resolution"
        else:
            action = "supplementary_review"

        rows.append(
            {
                "feature_id": fid,
                "rt_min": first_value(row, ["rt_min", "candidate_rt_min", "best_feature_rt_min"]),
                "mz": first_value(row, ["mz", "candidate_mz", "precursor_mz", "best_feature_mz"]),
                "candidate_name": name,
                "current_bucket": bucket,
                "peak_link_status": peak_link,
                "coelution_status": coelution_status,
                "isomer_status": isomer_status,
                "fragment_logic_status": fragment_logic,
                "risk_flags": ";".join(sorted(set(flags))),
                "recommended_action": action,
            }
        )

    summary = {
        "rows": len(rows),
        "status_counts": {},
        "action_counts": {},
        "rule": "Rows with coelution, weak MS2 linkage, same-m/z multi-RT, or weak fragments cannot be promoted to exact manuscript names without stronger evidence.",
    }
    for row in rows:
        summary["status_counts"][row["coelution_status"]] = summary["status_counts"].get(row["coelution_status"], 0) + 1
        summary["action_counts"][row["recommended_action"]] = summary["action_counts"].get(row["recommended_action"], 0) + 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "peak_coelution_isomer_gate.csv", rows)
    (args.out_dir / "peak_coelution_isomer_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
