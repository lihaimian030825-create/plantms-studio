#!/usr/bin/env python3
"""Cross-validate two LC-MS feature tables by precursor m/z and RT."""

from __future__ import annotations

import argparse
import csv
import json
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
    lowered = {key.lower().strip(): key for key in row}
    for name in names:
        if row.get(name) not in ("", None):
            return str(row[name]).strip()
        key = lowered.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def to_float(value: str) -> float | None:
    if value in ("", "NA", "N/A", "-", None):
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def normalize(rows: list[dict[str, str]], label: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        mz = to_float(first(row, ["mz", "precursor_mz", "candidate_mz", "Average Mz", "average_mz", "feature_mz", "row m/z", "m/z"]))
        rt = to_float(first(row, ["rt_min", "candidate_rt_min", "rt", "Average Rt(min)", "average_rt", "feature_rt", "RT (min)", "retention_time"]))
        if mz is None:
            continue
        fid = first(row, ["feature_id", "candidate_peak_id", "Alignment ID", "PeakID", "row_id", "id"]) or f"{label}_{idx:06d}"
        out.append(
            {
                "source_label": label,
                "feature_id": fid,
                "mz": mz,
                "rt_min": rt,
                "annotation": first(row, ["annotation", "Name", "Metabolite name", "candidate_annotations", "initial_annotation"]),
            }
        )
    return out


def best_match(feature: dict[str, Any], candidates: list[dict[str, Any]], ppm: float, rt_tol: float) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_score: float | None = None
    for other in candidates:
        mz_delta_ppm = abs(ppm_error(float(other["mz"]), float(feature["mz"])))
        if mz_delta_ppm > ppm:
            continue
        rt_a = feature.get("rt_min")
        rt_b = other.get("rt_min")
        rt_delta = None
        if rt_a is not None and rt_b is not None:
            rt_delta = abs(float(rt_a) - float(rt_b))
            if rt_delta > rt_tol:
                continue
        score = mz_delta_ppm + ((rt_delta or 0.0) * 10.0)
        if best_score is None or score < best_score:
            best_score = score
            best = dict(other)
            best["ppm_error_abs"] = mz_delta_ppm
            best["rt_delta_min"] = rt_delta
    return best


def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-validate MS-DIAL/MZmine/vendor feature tables by m/z and RT.")
    parser.add_argument("--primary", required=True, type=Path)
    parser.add_argument("--secondary", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--primary-label", default="primary")
    parser.add_argument("--secondary-label", default="secondary")
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.10)
    args = parser.parse_args()

    primary = normalize(read_csv(args.primary), args.primary_label)
    secondary = normalize(read_csv(args.secondary), args.secondary_label)
    matched_secondary_ids: set[str] = set()
    rows: list[dict[str, Any]] = []
    for item in primary:
        match = best_match(item, secondary, args.ppm, args.rt_tolerance_min)
        if match:
            matched_secondary_ids.add(str(match["feature_id"]))
            status = "cross_validated_mz_rt"
        else:
            status = "primary_only_review"
        rows.append(
            {
                "cross_validation_status": status,
                "primary_label": args.primary_label,
                "primary_feature_id": item["feature_id"],
                "primary_mz": f"{float(item['mz']):.6f}",
                "primary_rt_min": "" if item.get("rt_min") is None else f"{float(item['rt_min']):.4f}",
                "primary_annotation": item.get("annotation", ""),
                "secondary_label": args.secondary_label,
                "secondary_feature_id": "" if not match else match["feature_id"],
                "secondary_mz": "" if not match else f"{float(match['mz']):.6f}",
                "secondary_rt_min": "" if not match or match.get("rt_min") is None else f"{float(match['rt_min']):.4f}",
                "secondary_annotation": "" if not match else match.get("annotation", ""),
                "ppm_error_abs": "" if not match else f"{float(match['ppm_error_abs']):.3f}",
                "rt_delta_min": "" if not match or match.get("rt_delta_min") is None else f"{float(match['rt_delta_min']):.4f}",
            }
        )
    for item in secondary:
        if str(item["feature_id"]) in matched_secondary_ids:
            continue
        rows.append(
            {
                "cross_validation_status": "secondary_only_review",
                "primary_label": args.primary_label,
                "primary_feature_id": "",
                "primary_mz": "",
                "primary_rt_min": "",
                "primary_annotation": "",
                "secondary_label": args.secondary_label,
                "secondary_feature_id": item["feature_id"],
                "secondary_mz": f"{float(item['mz']):.6f}",
                "secondary_rt_min": "" if item.get("rt_min") is None else f"{float(item['rt_min']):.4f}",
                "secondary_annotation": item.get("annotation", ""),
                "ppm_error_abs": "",
                "rt_delta_min": "",
            }
        )

    counts: dict[str, int] = {}
    for row in rows:
        status = str(row["cross_validation_status"])
        counts[status] = counts.get(status, 0) + 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    matrix = args.out_dir / "feature_cross_validation_matrix.csv"
    write_csv(matrix, rows)
    summary = {
        "status": "complete_feature_cross_validation",
        "primary": str(args.primary),
        "secondary": str(args.secondary),
        "primary_label": args.primary_label,
        "secondary_label": args.secondary_label,
        "ppm": args.ppm,
        "rt_tolerance_min": args.rt_tolerance_min,
        "primary_features": len(primary),
        "secondary_features": len(secondary),
        "counts": counts,
        "matrix": str(matrix),
        "interpretation": "cross_validated_mz_rt rows are stronger feature evidence; primary_only_review and secondary_only_review remain recall/review candidates.",
    }
    (args.out_dir / "feature_cross_validation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
