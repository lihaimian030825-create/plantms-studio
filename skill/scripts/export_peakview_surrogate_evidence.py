#!/usr/bin/env python3
"""Export PeakView-like evidence without PeakView/SCIEX OS.

This is a conservative fallback for workstations where PeakView, SCIEX OS, or
Analyst are not installed or cannot be automated. It exports mzML-derived EIC
images/audits and builds an automated PeakView surrogate review table.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
EXTRACT_EIC = SKILL_DIR / "scripts" / "extract_eic_peak_images.py"
BUILD_SURROGATE = SKILL_DIR / "scripts" / "build_automated_peakview_surrogate_review.py"


def count_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = csv.reader(handle)
        try:
            next(reader)
        except StopIteration:
            return 0
        return sum(1 for _ in reader)


def run(command: list[str], cwd: Path, timeout: int) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return {
            "command": command,
            "cwd": str(cwd),
            "started_utc": started,
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "command": command,
            "cwd": str(cwd),
            "started_utc": started,
            "returncode": None,
            "stdout": exc.stdout or "",
            "stderr": exc.stderr or "",
            "timed_out": True,
            "timeout_seconds": timeout,
        }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Export mzML-derived PeakView surrogate evidence.")
    parser.add_argument("--mzml", required=True, type=Path)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--existing-eic-audit", type=Path)
    parser.add_argument("--ppm-tolerance", type=float, default=10.0)
    parser.add_argument("--mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--rt-window-min", type=float, default=1.0)
    parser.add_argument("--local-rt-window-min", type=float, default=0.15)
    parser.add_argument("--apex-tolerance-min", type=float, default=0.20)
    parser.add_argument("--max-peak-width-min", type=float, default=1.50)
    parser.add_argument("--max-features", type=int, default=0)
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    eic_dir = out_dir / "eic_peak_images"
    surrogate_dir = out_dir / "automated_peakview_surrogate"
    logs_dir = out_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "tool": "PeakView surrogate export",
        "status": "not_started",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mzml": str(args.mzml.resolve()),
        "features": str(args.features.resolve()),
        "out_dir": str(out_dir),
        "limitations": [
            "This is not a vendor PeakView/SCIEX OS export.",
            "It exports mzML-derived EIC images, peak-shape metrics, and conservative automated review calls.",
            "Automated pass can support tentative rows; automated review/demote cannot promote rows without vendor/manual evidence, standards, blank/QC, or equivalent support.",
        ],
    }

    missing = []
    for path, label in [(args.mzml, "mzML"), (args.features, "features")]:
        if not path.exists():
            missing.append(f"{label} not found: {path}")
    if not EXTRACT_EIC.exists():
        missing.append(f"extract_eic_peak_images.py not found: {EXTRACT_EIC}")
    if not BUILD_SURROGATE.exists():
        missing.append(f"build_automated_peakview_surrogate_review.py not found: {BUILD_SURROGATE}")
    if missing:
        manifest["status"] = "blocked_missing_input"
        manifest["missing"] = missing
        write_json(out_dir / "peakview_surrogate_export_manifest.json", manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 2

    if args.existing_eic_audit and args.existing_eic_audit.exists():
        eic_audit = args.existing_eic_audit.resolve()
        manifest["eic_step"] = {
            "status": "reused_existing_eic_audit",
            "eic_audit": str(eic_audit),
        }
    else:
        eic_cmd = [
            args.python,
            str(EXTRACT_EIC),
            "--mzml",
            str(args.mzml),
            "--features",
            str(args.features),
            "--out-dir",
            str(eic_dir),
            "--ppm-tolerance",
            str(args.ppm_tolerance),
            "--mz-abs-tolerance",
            str(args.mz_abs_tolerance),
            "--rt-window-min",
            str(args.rt_window_min),
            "--local-rt-window-min",
            str(args.local_rt_window_min),
            "--apex-tolerance-min",
            str(args.apex_tolerance_min),
            "--max-peak-width-min",
            str(args.max_peak_width_min),
        ]
        if args.max_features:
            eic_cmd += ["--max-features", str(args.max_features)]
        eic_result = run(eic_cmd, Path.cwd(), args.timeout_seconds)
        (logs_dir / "extract_eic_stdout.txt").write_text(eic_result["stdout"], encoding="utf-8")
        (logs_dir / "extract_eic_stderr.txt").write_text(eic_result["stderr"], encoding="utf-8")
        manifest["eic_step"] = {
            "command": eic_cmd,
            "returncode": eic_result["returncode"],
            "timed_out": eic_result["timed_out"],
            "logs": {
                "stdout": str(logs_dir / "extract_eic_stdout.txt"),
                "stderr": str(logs_dir / "extract_eic_stderr.txt"),
            },
        }
        if eic_result["timed_out"] or eic_result["returncode"] != 0:
            manifest["status"] = "blocked_eic_export_failed"
            write_json(out_dir / "peakview_surrogate_export_manifest.json", manifest)
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
            return 3
        eic_audit = eic_dir / "eic_peak_image_audit.csv"

    surrogate_cmd = [
        args.python,
        str(BUILD_SURROGATE),
        "--features",
        str(args.features),
        "--eic-audit",
        str(eic_audit),
        "--out-dir",
        str(surrogate_dir),
    ]
    surrogate_result = run(surrogate_cmd, Path.cwd(), args.timeout_seconds)
    (logs_dir / "surrogate_stdout.txt").write_text(surrogate_result["stdout"], encoding="utf-8")
    (logs_dir / "surrogate_stderr.txt").write_text(surrogate_result["stderr"], encoding="utf-8")
    review_csv = surrogate_dir / "automated_peakview_surrogate_review.csv"
    summary_json = surrogate_dir / "automated_peakview_surrogate_summary.json"
    manifest["surrogate_step"] = {
        "command": surrogate_cmd,
        "returncode": surrogate_result["returncode"],
        "timed_out": surrogate_result["timed_out"],
        "logs": {
            "stdout": str(logs_dir / "surrogate_stdout.txt"),
            "stderr": str(logs_dir / "surrogate_stderr.txt"),
        },
    }
    manifest["outputs"] = {
        "eic_audit": str(eic_audit),
        "surrogate_review": str(review_csv),
        "surrogate_summary": str(summary_json),
        "eic_rows": count_rows(eic_audit),
        "surrogate_rows": count_rows(review_csv),
    }
    if surrogate_result["timed_out"] or surrogate_result["returncode"] != 0:
        manifest["status"] = "blocked_surrogate_review_failed"
        write_json(out_dir / "peakview_surrogate_export_manifest.json", manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 4

    manifest["status"] = "usable_partial_peakview_surrogate_export"
    manifest["completed_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(out_dir / "peakview_surrogate_export_manifest.json", manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
