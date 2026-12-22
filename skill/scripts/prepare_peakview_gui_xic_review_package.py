#!/usr/bin/env python3
"""Prepare an auditable PeakView GUI candidate-XIC review package.

This script does not pretend to control PeakView when GUI automation is not
available. It lands the required target list, expected export names, and current
blocking status so PeakView candidate-level XIC review cannot be silently
skipped. If exported XIC/screenshot files already exist, it records coverage.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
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


def safe_name(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return text[:80] or "candidate"


def build_targets(
    rows: list[dict[str, str]],
    out_dir: Path,
    max_candidates: int,
    mass_width_da: float,
) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        mz = to_float(first(row, ["mz", "precursor_mz", "candidate_mz", "Precursor m/z", "Average Mz"]))
        if mz is None:
            continue
        rt = to_float(first(row, ["rt_min", "candidate_rt_min", "rt", "RT (min)", "Average Rt(min)"]))
        feature_id = first(row, ["feature_id", "candidate_peak_id", "Alignment ID", "PeakID", "id"]) or f"candidate_{idx:04d}"
        name = first(
            row,
            [
                "refined_compound_name",
                "annotation",
                "initial_annotation",
                "candidate_annotations",
                "compound",
                "Name",
            ],
        )
        review_id = f"PVXIC_{len(targets) + 1:04d}_{safe_name(feature_id)}"
        targets.append(
            {
                "review_id": review_id,
                "feature_id": feature_id,
                "candidate_name": name,
                "rt_min": "" if rt is None else f"{rt:.4f}",
                "center_mz": f"{mz:.6f}",
                "mass_width_da": f"{mass_width_da:.6f}",
                "left_mz": f"{mz - mass_width_da / 2:.6f}",
                "right_mz": f"{mz + mass_width_da / 2:.6f}",
                "expected_tic_export": str(out_dir / "exports" / f"{review_id}_tic.txt"),
                "expected_xic_export": str(out_dir / "exports" / f"{review_id}_xic.txt"),
                "expected_screenshot": str(out_dir / "screenshots" / f"{review_id}_xic.png"),
                "manual_decision": "pending_peakview_gui_review",
                "blocking_reason": "candidate_level_peakview_xic_export_missing",
            }
        )
        if max_candidates and len(targets) >= max_candidates:
            break
    return targets


def mark_export_coverage(targets: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    counts = {"total": len(targets), "xic_export_found": 0, "screenshot_found": 0, "complete_rows": 0}
    for row in targets:
        xic = Path(str(row["expected_xic_export"]))
        screenshot = Path(str(row["expected_screenshot"]))
        xic_ok = xic.exists() and xic.stat().st_size > 0
        screenshot_ok = screenshot.exists() and screenshot.stat().st_size > 0
        row["xic_export_status"] = "present" if xic_ok else "missing"
        row["screenshot_status"] = "present" if screenshot_ok else "missing"
        if xic_ok:
            counts["xic_export_found"] += 1
        if screenshot_ok:
            counts["screenshot_found"] += 1
        if xic_ok and screenshot_ok:
            counts["complete_rows"] += 1
            row["manual_decision"] = "ready_for_vendor_export_validation"
            row["blocking_reason"] = ""
    return targets, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare PeakView GUI candidate-XIC review targets and gate status.")
    parser.add_argument("--raw-wiff", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-candidates", type=int, default=0)
    parser.add_argument("--mass-width-da", type=float, default=0.04)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "exports").mkdir(exist_ok=True)
    (args.out_dir / "screenshots").mkdir(exist_ok=True)

    candidate_rows = read_csv(args.candidates)
    targets = build_targets(candidate_rows, args.out_dir, args.max_candidates, args.mass_width_da)
    targets, counts = mark_export_coverage(targets)
    target_csv = args.out_dir / "peakview_gui_xic_targets.csv"
    write_csv(target_csv, targets)

    status = "complete_candidate_xic_export_files_present" if counts["total"] and counts["complete_rows"] == counts["total"] else "blocked_pending_peakview_gui_exports"
    status_rows = [
        {
            "evidence_layer": "PeakView_candidate_XIC_vendor_review",
            "status": "complete" if status.startswith("complete") else "blocked_peakview_candidate_xic_missing",
            "raw_wiff": str(args.raw_wiff),
            "candidate_table": str(args.candidates),
            "target_csv": str(target_csv),
            "candidate_count": counts["total"],
            "complete_rows": counts["complete_rows"],
            "blocking_reason": "" if status.startswith("complete") else "PeakView GUI XIC text exports and screenshots are required for each target row.",
        }
    ]
    status_csv = args.out_dir / "peakview_current_status.csv"
    write_csv(status_csv, status_rows)

    manifest = {
        "status": status,
        "raw_wiff": str(args.raw_wiff),
        "candidate_table": str(args.candidates),
        "target_csv": str(target_csv),
        "peakview_current_status": str(status_csv),
        "counts": counts,
        "required_next_step": (
            "Open PeakView, extract each target center_mz with mass_width_da, export XIC Data as Text, "
            "save screenshot, then run validate_peakview_vendor_exports.py and merge the review table."
        ),
    }
    manifest_path = args.out_dir / "peakview_gui_xic_review_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
