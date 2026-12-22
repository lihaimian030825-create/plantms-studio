#!/usr/bin/env python
"""Rebuild Step 4 row-level feature table after hardened peak evidence changes."""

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


def index_by_feature_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        fid = first(row, ["feature_id", "feature_id_audit"])
        if fid:
            out[fid] = row
    return out


def row_bucket(row: dict[str, str]) -> str:
    link = first(row, ["mgf_link_status"]).lower()
    peak = first(row, ["peak_evidence_status"]).lower()
    fragments = first(row, ["linked_mgf_fragment_count"])
    has_ms2 = bool(first(row, ["linked_mgf_title", "linked_mgf_precursor_mz", "linked_mgf_rt_min"]))
    try:
        frag_count = int(float(fragments)) if fragments else 0
    except Exception:
        frag_count = 0
    clean = link in {"clean_ms2_link", "linked_ms2"} or ("clean" in link and "link" in link)
    ambiguous = "ambiguous" in link
    weak = "weak" in link or frag_count < 3
    peak_pass = peak == "peak_evidence_pass"
    if clean and peak_pass and not weak:
        return "strict_feature_ms2_eic_pass"
    if (clean or ambiguous) and peak_pass:
        return "ms2_present_eic_pass_review_linkage"
    if (clean or ambiguous) and peak:
        return "linked_ms2_eic_or_peak_review"
    if has_ms2:
        return "ms2_present_review"
    return "review_or_internal"


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge hardened peak evidence into Step 4 row-level features.")
    parser.add_argument("--base-step4", required=True, type=Path)
    parser.add_argument("--peak-evidence", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    base_rows = read_csv(args.base_step4)
    peak_rows = index_by_feature_id(read_csv(args.peak_evidence))
    out_rows: list[dict[str, Any]] = []
    for row in base_rows:
        fid = first(row, ["feature_id"])
        merged = dict(row)
        peak = peak_rows.get(fid, {})
        for key, value in peak.items():
            if key in {
                "peak_evidence_status",
                "peak_evidence_flags",
                "audit_rt_width_min",
                "audit_ms2_rt_delta_min",
                "eic_status_audit",
                "eic_local_peak_status_audit",
                "eic_local_expected_rt_delta_min_audit",
                "eic_local_signal_to_noise_audit",
                "eic_neighbor_dominance_ratio_audit",
            }:
                merged[key] = value
        merged["step4_row_bucket"] = row_bucket(merged)
        out_rows.append(merged)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "step4_msdial_row_level_features.csv", out_rows)
    summary = {
        "base_step4": str(args.base_step4),
        "peak_evidence": str(args.peak_evidence),
        "rows": len(out_rows),
        "peak_rows_merged": len(peak_rows),
        "bucket_counts": dict(Counter(row["step4_row_bucket"] for row in out_rows)),
        "peak_evidence_status_counts": dict(Counter(row.get("peak_evidence_status", "") for row in out_rows)),
        "status": "ok",
    }
    (args.out_dir / "step4_msdial_row_level_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
