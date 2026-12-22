#!/usr/bin/env python
"""Build a no-human automated surrogate for PeakView-style peak review."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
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
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(str(value).strip())
    except Exception:
        return None


def index_by_feature_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        fid = first(row, ["feature_id", "feature_id_audit"])
        if fid:
            out[fid] = row
    return out


def decision(feature: dict[str, str], eic: dict[str, str], min_snr: float, review_snr: float, max_neighbor: float) -> tuple[str, str]:
    reasons: list[str] = []
    peak_status = first(feature, ["peak_evidence_status"]).lower()
    link_status = first(feature, ["mgf_link_status"]).lower()
    step4 = first(feature, ["step4_row_bucket"]).lower()
    snr = to_float(first(eic, ["local_signal_to_noise", "eic_local_signal_to_noise_audit"]))
    neighbor = to_float(first(eic, ["neighbor_dominance_ratio", "eic_neighbor_dominance_ratio_audit"]))
    local_status = first(eic, ["local_peak_status", "eic_local_peak_status_audit"]).lower()
    flags = ";".join(
        value
        for value in [
            first(feature, ["peak_evidence_flags"]).lower(),
            first(eic, ["shape_flags"]).lower(),
            first(eic, ["local_shape_flags"]).lower(),
        ]
        if value
    )

    if peak_status == "review_or_demote":
        reasons.append("peak_evidence_review_or_demote")
    if "missing_ms2_link" in flags or "missing_ms2_rt" in flags:
        reasons.append("missing_ms2_link")
    if "ms2_off_apex" in flags:
        reasons.append("ms2_off_apex")
    if snr is not None and snr < min_snr:
        reasons.append("snr_below_fail_threshold")
    elif snr is not None and snr < review_snr:
        reasons.append("snr_review_threshold")
    if neighbor is not None and neighbor >= max_neighbor:
        reasons.append("neighbor_dominates")
    if "coelution_possible" in flags or "neighbor" in flags or "shoulder" in flags or "split" in flags:
        reasons.append("coelution_or_shape_risk")
    if local_status and local_status != "local_peak_pass":
        reasons.append("local_peak_not_pass")
    if "ambiguous" in link_status:
        reasons.append("ambiguous_ms2_link")
    if "weak" in link_status:
        reasons.append("weak_ms2_link")

    fatal = {"missing_ms2_link", "ms2_off_apex", "snr_below_fail_threshold", "neighbor_dominates"}
    if fatal.intersection(reasons):
        return "auto_demote_or_do_not_report", ";".join(dict.fromkeys(reasons))
    if reasons:
        return "auto_review_only", ";".join(dict.fromkeys(reasons))
    if step4 == "strict_feature_ms2_eic_pass" and peak_status == "peak_evidence_pass":
        return "auto_peakview_surrogate_pass", "all_automated_peak_gates_pass"
    return "auto_review_only", "not_strict_feature_ms2_eic_pass"


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an automated, no-human PeakView surrogate review table.")
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--eic-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--min-snr", type=float, default=3.0)
    parser.add_argument("--review-snr", type=float, default=10.0)
    parser.add_argument("--max-neighbor-dominance", type=float, default=2.0)
    args = parser.parse_args()

    features = read_csv(args.features)
    eic_rows = index_by_feature_id(read_csv(args.eic_audit))
    out_rows: list[dict[str, Any]] = []
    for row in features:
        fid = first(row, ["feature_id", "feature_id_audit"])
        eic = eic_rows.get(fid, {})
        call, reasons = decision(row, eic, args.min_snr, args.review_snr, args.max_neighbor_dominance)
        out_rows.append(
            {
                "feature_id": fid,
                "rt_min": first(row, ["rt_apex_min", "rt_min"]),
                "mz": first(row, ["mz"]),
                "mgf_link_status": first(row, ["mgf_link_status"]),
                "step4_row_bucket": first(row, ["step4_row_bucket"]),
                "peak_evidence_status": first(row, ["peak_evidence_status"]),
                "local_signal_to_noise": first(eic, ["local_signal_to_noise", "eic_local_signal_to_noise_audit"]),
                "neighbor_dominance_ratio": first(eic, ["neighbor_dominance_ratio", "eic_neighbor_dominance_ratio_audit"]),
                "eic_image": first(eic, ["eic_image"]),
                "automated_peakview_surrogate_decision": call,
                "automated_review_reasons": reasons,
                "manual_review_required": "no_for_demote_yes_for_promotion",
                "interpretation": "Use as no-human conservative replacement: pass can support tentative rows; review/demote cannot be promoted without vendor/manual evidence.",
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "automated_peakview_surrogate_review.csv", out_rows)
    summary = {
        "features": len(out_rows),
        "decision_counts": dict(Counter(row["automated_peakview_surrogate_decision"] for row in out_rows)),
        "min_snr": args.min_snr,
        "review_snr": args.review_snr,
        "max_neighbor_dominance": args.max_neighbor_dominance,
        "status": "ok",
    }
    (args.out_dir / "automated_peakview_surrogate_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
