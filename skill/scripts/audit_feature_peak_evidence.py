#!/usr/bin/env python
"""Audit peak-shape and MS1-MS2 linkage evidence in an LC-MS feature table."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(str(value).strip())
    except Exception:
        return None


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key is not None:
            return row.get(key, "")
    for name in names:
        needle = name.lower()
        for low, key in lower.items():
            if needle in low:
                return row.get(key, "")
    return ""


def eic_by_feature(path: Path | None) -> dict[str, dict[str, str]]:
    if not path or not path.exists():
        return {}
    rows = read_csv(path)
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = first(row, ["feature_id", "feature_id_audit", "Feature ID", "id"])
        if feature_id:
            out[feature_id] = row
    return out


def audit_row(
    row: dict[str, str],
    args: argparse.Namespace,
    idx: int,
    eic_rows: dict[str, dict[str, str]],
) -> dict[str, str]:
    feature_id = first(row, ["feature_id", "Feature ID", "peak_id", "Peak ID", "Alignment ID", "id"]) or f"F{idx + 1:05d}"
    rt = to_float(first(row, ["rt_min", "RT", "retention time", "Average Rt(min)", "apex_rt"]))
    rt_start = to_float(first(row, ["rt_start_min", "rt_start", "start_rt", "RT start", "left_rt"]))
    rt_end = to_float(first(row, ["rt_end_min", "rt_end", "end_rt", "RT end", "right_rt"]))
    ms2_rt = to_float(first(row, ["linked_mgf_rt_min", "ms2_rt", "MS2 RT", "fragment_rt", "MS/MS RT", "acquisition_rt", "peakview_rt_min"]))
    mz = to_float(first(row, ["mz", "m/z", "precursor_mz", "Average Mz", "feature_mz"]))
    ms2_id = first(
        row,
        ["linked_mgf_scan", "linked_mgf_title", "ms2_spectrum_id", "MS2 spectrum", "MS/MS spectrum", "spectrum_id", "scan"],
    )
    peak_shape = first(row, ["peak_shape", "EIC peak shape", "eic_peak_shape", "manual_peak_shape", "shape_status"]).lower()
    baseline_ok = first(row, ["baseline_ok", "baseline ok", "baseline_noise", "baseline/noise"]).lower()
    coelution = first(row, ["coelution", "coeluted", "coelution_status"]).lower()
    blank_flag = first(row, ["blank_flag", "blank peak visible", "blank_peak_visible", "background_flag"]).lower()
    ms1_ms2_aligned = first(row, ["ms1_ms2_aligned", "MS1-MS2 aligned", "ms1 ms2 aligned"]).lower()
    ms2_near_apex = first(row, ["ms2_near_apex", "MS2 near apex", "ms2 apex"]).lower()
    eic = eic_rows.get(feature_id) or eic_rows.get(first(row, ["feature_id_audit"]))
    eic_status = ""
    local_peak_status = ""
    eic_shape_flags = ""
    eic_local_delta = None
    eic_local_width = None
    eic_signal_to_noise = None
    eic_neighbor_dominance = None
    if eic:
        eic_status = first(eic, ["eic_status"]).lower()
        local_peak_status = first(eic, ["local_peak_status"]).lower()
        eic_shape_flags = ";".join(
            value
            for value in (
                first(eic, ["shape_flags"]),
                first(eic, ["local_shape_flags"]),
            )
            if value
        ).lower()
        eic_local_delta = to_float(first(eic, ["local_expected_rt_delta_min", "expected_rt_delta_min"]))
        eic_local_width = to_float(first(eic, ["local_peak_width_10pct_min", "peak_width_10pct_min"]))
        eic_signal_to_noise = to_float(first(eic, ["local_signal_to_noise", "signal_to_noise"]))
        eic_neighbor_dominance = to_float(first(eic, ["neighbor_dominance_ratio"]))

    flags: list[str] = []
    if rt is None:
        flags.append("missing_rt")
    if mz is None:
        flags.append("missing_mz")
    if not ms2_id and ms2_rt is None and ms1_ms2_aligned not in {"yes", "true", "pass"}:
        flags.append("missing_ms2_link")
    rt_width = None
    if rt_start is not None and rt_end is not None and rt_end > rt_start:
        rt_width = max(0.0, rt_end - rt_start)
        if rt_width > args.max_peak_width_min:
            flags.append("peak_width_too_wide")
    elif eic_local_width is not None:
        rt_width = eic_local_width
        if rt_width > args.max_peak_width_min:
            flags.append("eic_peak_width_too_wide")
    else:
        flags.append("missing_peak_width")
    ms2_rt_delta = None
    if rt is not None and ms2_rt is not None:
        ms2_rt_delta = abs(ms2_rt - rt)
        if ms2_rt_delta > args.ms2_rt_tolerance_min:
            flags.append("ms2_off_apex_or_rt_mismatch")
    elif ms2_rt is None and ms2_near_apex not in {"yes", "true", "pass"}:
        flags.append("missing_ms2_rt")
    if ms1_ms2_aligned in {"no", "false", "fail"} or ms2_near_apex in {"no", "false", "fail"}:
        flags.append("manual_ms1_ms2_not_aligned")
    if peak_shape in {"fail", "bad", "poor"}:
        flags.append("bad_peak_shape")
    elif peak_shape in {"pass", "good", "yes"}:
        pass
    elif local_peak_status == "local_peak_pass" and eic_status == "eic_extracted":
        pass
    elif local_peak_status:
        flags.append(local_peak_status)
    elif not peak_shape:
        flags.append("peak_shape_not_reviewed")
    if eic_local_delta is not None and eic_local_delta > args.ms2_rt_tolerance_min:
        flags.append("eic_apex_rt_mismatch_review")
    if eic_signal_to_noise is not None and eic_signal_to_noise < 3:
        flags.append("eic_low_snr_fail")
    elif eic_signal_to_noise is not None and eic_signal_to_noise < 10:
        flags.append("eic_low_snr_review")
    if eic_neighbor_dominance is not None and eic_neighbor_dominance >= 2:
        flags.append("neighbor_dominates_window")
    if baseline_ok in {"no", "false", "fail", "questionable"}:
        flags.append("baseline_or_noise_questionable")
    if coelution in {"yes", "true", "fail", "major"}:
        flags.append("coelution_possible")
    elif any(token in eic_shape_flags for token in ("neighbor", "coelut", "shoulder", "split")):
        flags.append("coelution_possible")
    elif eic and not eic_shape_flags:
        pass
    elif not coelution:
        flags.append("coelution_not_reviewed")
    if blank_flag in {"yes", "true", "visible", "high"}:
        flags.append("blank_signal_visible")

    hard = {
        "missing_rt",
        "missing_mz",
        "bad_peak_shape",
        "blank_signal_visible",
        "ms2_off_apex_or_rt_mismatch",
        "manual_ms1_ms2_not_aligned",
        "eic_low_snr_fail",
        "neighbor_dominates_window",
    }
    if hard.intersection(flags):
        status = "review_or_demote"
    elif flags:
        status = "usable_but_needs_manual_review"
    else:
        status = "peak_evidence_pass"

    out = dict(row)
    out.update(
        {
            "feature_id_audit": feature_id,
            "peak_evidence_status": status,
            "peak_evidence_flags": ";".join(flags),
            "audit_rt_min": "" if rt is None else f"{rt:.5f}",
            "audit_mz": "" if mz is None else f"{mz:.6f}",
            "audit_rt_width_min": "" if rt_width is None else f"{rt_width:.5f}",
            "audit_ms2_rt_delta_min": "" if ms2_rt_delta is None else f"{ms2_rt_delta:.5f}",
            "eic_status_audit": eic_status,
            "eic_local_peak_status_audit": local_peak_status,
            "eic_local_expected_rt_delta_min_audit": "" if eic_local_delta is None else f"{eic_local_delta:.5f}",
            "eic_local_signal_to_noise_audit": "" if eic_signal_to_noise is None else f"{eic_signal_to_noise:.3f}",
            "eic_neighbor_dominance_ratio_audit": ""
            if eic_neighbor_dominance is None
            else f"{eic_neighbor_dominance:.3f}",
        }
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit feature-level peak evidence and MS1-MS2 RT linkage.")
    parser.add_argument("--feature-table", required=True, type=Path)
    parser.add_argument("--eic-audit", type=Path, help="Optional eic_peak_image_audit.csv to merge peak-shape evidence.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ms2-rt-tolerance-min", type=float, default=0.15)
    parser.add_argument("--max-peak-width-min", type=float, default=1.50)
    args = parser.parse_args()

    rows = read_csv(args.feature_table)
    eic_rows = eic_by_feature(args.eic_audit)
    audited = [audit_row(row, args, idx, eic_rows) for idx, row in enumerate(rows)]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    fields = list(audited[0].keys()) if audited else [
        "feature_id_audit",
        "peak_evidence_status",
        "peak_evidence_flags",
    ]
    with (args.out_dir / "feature_peak_evidence_audit.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(audited)
    summary = {
        "feature_table": str(args.feature_table),
        "features": len(audited),
        "eic_audit": str(args.eic_audit) if args.eic_audit else "",
        "eic_rows_merged": len(eic_rows),
        "status_counts": dict(Counter(row["peak_evidence_status"] for row in audited)),
        "flag_counts": dict(Counter(flag for row in audited for flag in row["peak_evidence_flags"].split(";") if flag)),
        "ms2_rt_tolerance_min": args.ms2_rt_tolerance_min,
        "max_peak_width_min": args.max_peak_width_min,
    }
    (args.out_dir / "feature_peak_evidence_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
