#!/usr/bin/env python3
"""Coordinate PeakView surrogate, GUI review prep, vendor validation, and escalation planning.

This controller exists because the individual PeakView scripts are useful but
insufficient on their own. It lands a single auditable route summary that says
which PeakView evidence layer is actually complete, which layer is only partial,
and what the next required move is.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"


def run(command: list[str], log_path: Path) -> dict:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(command, text=True, capture_output=True)
    log_path.write_text(
        "COMMAND:\n"
        + " ".join(command)
        + "\n\nSTDOUT:\n"
        + proc.stdout
        + "\n\nSTDERR:\n"
        + proc.stderr,
        encoding="utf-8",
        errors="replace",
    )
    return {"command": command, "returncode": proc.returncode, "log": str(log_path)}


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    import csv

    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the PeakView escalation controller.")
    parser.add_argument("--analysis-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--raw-wiff", type=Path)
    parser.add_argument("--mzml", type=Path)
    parser.add_argument("--peakview-review", type=Path)
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--max-candidates", type=int, default=0)
    parser.add_argument(
        "--skip-sciex-converter-probe",
        action="store_true",
        help="Skip the slow raw-conversion probe; SCIEX converter is raw conversion, not candidate-level XIC evidence.",
    )
    args = parser.parse_args()

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    route_dir = out_dir / "peakview_route_control"
    route_dir.mkdir(parents=True, exist_ok=True)

    selected_route = "not_started"
    route_reason = "PeakView route not evaluated."
    route_artifacts: list[str] = []
    route_run: dict[str, object] = {}

    if args.peakview_review and args.peakview_review.exists():
        selected_route = "filled_peakview_manual_review"
        route_reason = "Filled PeakView/manual review table already supplied."
        route_artifacts = [str(args.peakview_review)]
    elif args.raw_wiff and args.mzml and args.candidates:
        fast_route_dir = route_dir / "fast_route"
        fast_cmd = [
            args.python,
            str(SCRIPTS / "run_peakview_fast_route_review.py"),
            "--raw-wiff",
            str(args.raw_wiff),
            "--mzml",
            str(args.mzml),
            "--candidates",
            str(args.candidates),
            "--out-dir",
            str(fast_route_dir),
        ]
        if args.tools_dir:
            fast_cmd.extend(["--tools-dir", str(args.tools_dir)])
        if args.max_candidates:
            fast_cmd.extend(["--max-features", str(args.max_candidates)])
        if args.skip_sciex_converter_probe:
            fast_cmd.append("--skip-sciex-converter-probe")
        route_run = run(fast_cmd, route_dir / "run_peakview_fast_route_review.log")
        manifest = read_json(fast_route_dir / "peakview_fast_route_manifest.json")
        route_artifacts = [str(path) for path in fast_route_dir.rglob("*") if path.is_file()]
        selected_route = str(manifest.get("selected_landed_route") or "targeted_mzml_eic")
        route_reason = str(manifest.get("selected_route_reason") or manifest.get("vendor_route_status") or "PeakView route resolved.")
    else:
        selected_route = "blocked_missing_input"
        route_reason = "PeakView route requires at least raw WIFF, mzML, and candidate table."

    if args.peakview_review and args.peakview_review.exists():
        escalation_source = args.peakview_review
    else:
        if not (args.raw_wiff and args.raw_wiff.exists() and args.mzml and args.candidates.exists()):
            escalation_source = None
        else:
            prep_dir = route_dir / "peakview_gui_review_package"
            prep_cmd = [
                args.python,
                str(SCRIPTS / "prepare_peakview_gui_xic_review_package.py"),
                "--raw-wiff",
                str(args.raw_wiff),
                "--candidates",
                str(args.candidates),
                "--out-dir",
                str(prep_dir),
            ]
            if args.max_candidates:
                prep_cmd.extend(["--max-candidates", str(args.max_candidates)])
            prep_run = run(prep_cmd, route_dir / "prepare_peakview_gui_xic_review_package.log")
            prep_manifest = read_json(prep_dir / "peakview_gui_xic_review_manifest.json")
            route_artifacts.extend([str(path) for path in prep_dir.rglob("*") if path.is_file()])
            route_run = {"fast_route": route_run, "prep_run": prep_run, "prep_status": prep_manifest.get("status")}
            escalation_source = prep_dir / "peakview_gui_xic_targets.csv"

    escalation_plan_dir = route_dir / "escalation_plan"
    escalation_cmd = [
        args.python,
        str(SCRIPTS / "build_peakview_escalation_plan.py"),
        "--evidence-matrix",
        str(args.candidates),
        "--out-dir",
        str(escalation_plan_dir),
    ]
    if args.peakview_review and args.peakview_review.exists():
        escalation_cmd.extend(["--vendor-review", str(args.peakview_review)])
    escalation_run = run(escalation_cmd, route_dir / "build_peakview_escalation_plan.log")
    escalation_manifest = read_json(escalation_plan_dir / "peakview_escalation_plan.json")
    route_artifacts.extend([str(path) for path in escalation_plan_dir.rglob("*") if path.is_file()])

    peakview_status_rows = []
    if args.peakview_review and args.peakview_review.exists():
        peakview_status_rows.append(
            {
                "evidence_layer": "PeakView_candidate_XIC_vendor_review",
                "status": "complete",
                "raw_wiff": str(args.raw_wiff or ""),
                "candidate_table": str(args.candidates),
                "target_csv": str(args.peakview_review),
                "candidate_count": len(read_csv_rows(args.candidates)),
                "complete_rows": len(read_csv_rows(args.peakview_review)),
                "blocking_reason": "",
            }
        )
    elif escalation_manifest.get("status") == "complete_review_plan":
        peakview_status_rows.append(
            {
                "evidence_layer": "PeakView_candidate_XIC_vendor_review",
                "status": "blocked_peakview_candidate_xic_missing",
                "raw_wiff": str(args.raw_wiff or ""),
                "candidate_table": str(args.candidates),
                "target_csv": str(escalation_source or ""),
                "candidate_count": len(read_csv_rows(args.candidates)),
                "complete_rows": 0,
                "blocking_reason": "candidate-level PeakView XIC text exports and screenshots are still required for vendor/manual completion.",
            }
        )
    if peakview_status_rows:
        write_csv(route_dir / "peakview_current_status.csv", peakview_status_rows)

    summary = {
        "status": "complete" if selected_route not in {"blocked_missing_input", "not_started"} else "blocked_missing_input",
        "selected_route": selected_route,
        "route_reason": route_reason,
        "route_artifacts": route_artifacts,
        "route_run": route_run,
        "escalation_run": escalation_run,
        "escalation_status": escalation_manifest.get("status"),
        "escalation_plan": str(escalation_plan_dir / "peakview_escalation_plan.csv"),
        "peakview_current_status": str(route_dir / "peakview_current_status.csv") if peakview_status_rows else "",
        "interpretation": "This controller does not fake PeakView. It lands one auditable route, then records whether completion is vendor/manual complete or only a fallback peak-review route.",
    }
    write_json(out_dir / "peakview_escalation_controller.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
