from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import median


def read_peakview_text(path: Path) -> tuple[list[dict[str, float]], list[str]]:
    warnings: list[str] = []
    if not path.exists():
        return [], [f"missing_file:{path}"]

    text = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    rows: list[dict[str, float]] = []
    header_seen = False
    time_idx = -1
    intensity_idx = -1

    for line in text:
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("\t")
        lowered = [part.strip().lower() for part in parts]
        if "time" in lowered and "intensity" in lowered:
            header_seen = True
            time_idx = lowered.index("time")
            intensity_idx = lowered.index("intensity")
            continue
        try:
            if header_seen:
                time_value = float(parts[time_idx])
                intensity_value = float(parts[intensity_idx])
            elif len(parts) >= 2:
                time_value = float(parts[0])
                intensity_value = float(parts[1])
            else:
                continue
            rows.append({"time_min": time_value, "intensity": intensity_value})
        except (ValueError, IndexError):
            warnings.append(f"unparsed_data_line:{stripped[:80]}")

    if not header_seen:
        warnings.append("headerless_numeric_two_column_export")
    if not rows:
        warnings.append("no_numeric_points")
    return rows, warnings


def summarize_trace(path: Path, export_type: str) -> dict[str, str]:
    rows, warnings = read_peakview_text(path)
    intensities = [row["intensity"] for row in rows]
    nonzero = [value for value in intensities if value > 0]
    if rows and intensities:
        apex = max(rows, key=lambda row: row["intensity"])
        baseline_values = sorted(intensities)[: max(1, min(len(intensities), int(len(intensities) * 0.2)))]
        baseline = median(baseline_values) if baseline_values else 0.0
        max_intensity = apex["intensity"]
        rt_start = min(row["time_min"] for row in rows)
        rt_end = max(row["time_min"] for row in rows)
        status = "pass_nonempty_peakview_export" if max_intensity > 0 else "fail_zero_intensity_export"
    else:
        apex = {"time_min": 0.0, "intensity": 0.0}
        baseline = 0.0
        max_intensity = 0.0
        rt_start = 0.0
        rt_end = 0.0
        status = "fail_no_numeric_points"

    return {
        "export_file": str(path),
        "export_type": export_type,
        "status": status,
        "points": str(len(rows)),
        "nonzero_points": str(len(nonzero)),
        "rt_start_min": f"{rt_start:.6g}",
        "rt_end_min": f"{rt_end:.6g}",
        "apex_rt_min": f"{apex['time_min']:.6g}",
        "max_intensity": f"{max_intensity:.6g}",
        "baseline_low20_median": f"{baseline:.6g}",
        "max_to_baseline_ratio": f"{(max_intensity / baseline):.6g}" if baseline > 0 else "",
        "warnings": ";".join(warnings),
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else [
        "export_file",
        "export_type",
        "status",
        "points",
        "nonzero_points",
        "rt_start_min",
        "rt_end_min",
        "apex_rt_min",
        "max_intensity",
        "baseline_low20_median",
        "max_to_baseline_ratio",
        "warnings",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate PeakView/SCIEX OS/Analyst vendor text exports and write an evidence manifest."
    )
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--raw-wiff", type=Path, default=None)
    parser.add_argument("--tic-export", action="append", default=[], type=Path)
    parser.add_argument("--xic-export", action="append", default=[], type=Path)
    parser.add_argument("--ms1-export", action="append", default=[], type=Path)
    parser.add_argument("--ms2-export", action="append", default=[], type=Path)
    parser.add_argument("--screenshot", action="append", default=[], type=Path)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []
    for export_type, files in [
        ("tic", args.tic_export),
        ("xic", args.xic_export),
        ("ms1", args.ms1_export),
        ("ms2", args.ms2_export),
    ]:
        for path in files:
            rows.append(summarize_trace(path, export_type))

    screenshots = []
    for path in args.screenshot:
        screenshots.append(
            {
                "file": str(path),
                "exists": path.exists(),
                "size_bytes": path.stat().st_size if path.exists() else 0,
            }
        )
    screenshot_files_present = bool(screenshots) and all(
        bool(item["exists"]) and int(item["size_bytes"]) > 0 for item in screenshots
    )
    text_exports_present = bool(rows) and all(row["status"].startswith("pass_") for row in rows)
    if text_exports_present:
        status = "complete_vendor_exports_present"
    elif screenshot_files_present:
        status = "complete_candidate_xic_screenshots_present"
    else:
        status = "blocked_or_partial_vendor_exports"

    manifest = {
        "tool": "PeakView/SCIEX OS/Analyst vendor export validator",
        "status": status,
        "raw_wiff": str(args.raw_wiff) if args.raw_wiff else "",
        "export_count": len(rows),
        "screenshot_count": len(screenshots),
        "exports": rows,
        "screenshots": screenshots,
        "interpretation": [
            "This manifest validates files already exported from vendor software.",
            "It does not prove Level 1 identity, blank cleanliness, QC stability, or exact isomer assignment.",
            "Use XIC apex and screenshot evidence as a peak-reality layer before final manuscript gating.",
        ],
    }

    write_csv(args.out_dir / "peakview_vendor_export_index.csv", rows)
    (args.out_dir / "peakview_vendor_export_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {args.out_dir / 'peakview_vendor_export_manifest.json'}")
    print(f"Wrote {args.out_dir / 'peakview_vendor_export_index.csv'}")
    return 0 if manifest["status"].startswith("complete_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
