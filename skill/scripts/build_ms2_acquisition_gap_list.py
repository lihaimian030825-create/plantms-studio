#!/usr/bin/env python3
"""Prioritize chromatographic MS1 features that lack usable linked MS2 spectra."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        value = str(row.get(name, "")).strip()
        if value:
            return value
    return ""


def number(value: str, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feature-table", required=True, type=Path)
    parser.add_argument("--feature-ms2-link-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--polarity", required=True, choices=["POS", "NEG"])
    parser.add_argument("--rt-padding-min", type=float, default=0.15)
    parser.add_argument("--top-n", type=int, default=500)
    args = parser.parse_args()

    features = read_csv(args.feature_table)
    links = read_csv(args.feature_ms2_link_audit)
    link_by_id = {first(row, ["feature_id", "feature_id_audit", "peak_id"]): row for row in links}
    gaps: list[dict[str, Any]] = []
    for index, feature in enumerate(features, 1):
        fid = first(feature, ["feature_id", "peak_id"]) or f"feature_{index:06d}"
        link = link_by_id.get(fid, {})
        status = first(link, ["mgf_link_status", "feature_mgf_link_status"]) or "no_link_audit_row"
        if status == "linked_ms2":
            continue
        mz = number(first(feature, ["precursor_mz", "mz", "feature_mz"]))
        rt = number(first(feature, ["rt_apex_min", "rt_min", "feature_rt"]))
        if mz <= 0:
            continue
        area = number(first(feature, ["area", "cluster_max_area", "feature_area"]))
        height = number(first(feature, ["height", "intensity"]))
        peak_shape = first(feature, ["peak_shape", "feature_detection_status"])
        gap_type = "missing_ms2" if status in {"no_ms2_link", "no_link_audit_row"} else "weak_or_unusable_ms2"
        gaps.append(
            {
                "feature_id": fid,
                "acquisition_priority_rank": "",
                "acquisition_priority_band": "",
                "gap_type": gap_type,
                "current_ms2_link_status": status,
                "current_ms2_link_flags": first(link, ["mgf_link_flags"]),
                "target_precursor_mz": f"{mz:.6f}",
                "target_rt_apex_min": f"{rt:.5f}",
                "target_rt_start_min": f"{max(0.0, rt - args.rt_padding_min):.5f}",
                "target_rt_end_min": f"{rt + args.rt_padding_min:.5f}",
                "feature_area": f"{area:.6g}",
                "feature_height": f"{height:.6g}",
                "peak_shape": peak_shape,
                "polarity": args.polarity,
                "recommended_acquisition": "targeted_ms2_or_iterative_exclusion_dda",
                "identity_limit": "ms1_only_no_exact_identity_until_usable_ms2_is_acquired",
                "priority_interpretation": "acquisition_priority_not_identity_confidence",
            }
        )
    gaps.sort(key=lambda row: (-number(str(row["feature_area"])), -number(str(row["feature_height"])), number(str(row["target_rt_apex_min"]))))
    for rank, row in enumerate(gaps, 1):
        row["acquisition_priority_rank"] = str(rank)
        row["acquisition_priority_band"] = "A" if rank <= 50 else "B" if rank <= 200 else "C"
    fields = list(gaps[0]) if gaps else [
        "feature_id", "acquisition_priority_rank", "acquisition_priority_band", "gap_type", "current_ms2_link_status",
        "target_precursor_mz", "target_rt_apex_min", "target_rt_start_min", "target_rt_end_min", "feature_area", "polarity",
        "recommended_acquisition", "identity_limit", "priority_interpretation",
    ]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    all_path = args.out_dir / "ms2_acquisition_gap_list.csv"
    with all_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(gaps)
    top_path = args.out_dir / "ms2_targeted_acquisition_top.csv"
    with top_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(gaps[: max(args.top_n, 0)])
    counts = Counter(str(row["gap_type"]) for row in gaps)
    summary = {
        "status": "complete_ms2_acquisition_gap_list",
        "input_chromatographic_features": len(features),
        "usable_linked_ms2_features": sum(first(row, ["mgf_link_status"]) == "linked_ms2" for row in links),
        "acquisition_gap_features": len(gaps),
        "gap_type_counts": dict(counts),
        "top_acquisition_rows": min(len(gaps), max(args.top_n, 0)),
        "outputs": {"all": str(all_path), "top": str(top_path)},
        "hard_statement": "This list prioritizes new MS2 acquisition and does not assign compound identities.",
    }
    (args.out_dir / "ms2_acquisition_gap_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
