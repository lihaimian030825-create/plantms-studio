#!/usr/bin/env python
"""Hard entry gate for plant LC-MS/MS raw analysis.

This script is intentionally narrow: it checks raw-file presence, SCIEX
WIFF/SCAN pairing, and the binding route fields before any conversion or
annotation step is allowed to start.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parents[1]
INFER_SCRIPT = SKILL_DIR / "scripts" / "infer_analysis_route.py"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def scan_candidates(raw_file: Path) -> list[Path]:
    return [
        Path(str(raw_file) + ".scan"),
        raw_file.with_suffix(raw_file.suffix + ".scan"),
        raw_file.with_suffix(".wiff.scan"),
    ]


def resolve_scan_file(raw_file: Path, explicit_scan: str | None) -> tuple[Path | None, list[str]]:
    warnings: list[str] = []
    if explicit_scan:
        scan = Path(explicit_scan).expanduser().resolve()
        expected = Path(str(raw_file) + ".scan").name
        if scan.name != expected:
            warnings.append("explicit_scan_filename_not_standard_raw_plus_scan")
        return scan, warnings
    for candidate in scan_candidates(raw_file):
        if candidate.exists():
            return candidate.resolve(), warnings
    return None, warnings


def run_route_inference(args: argparse.Namespace, raw_file: Path, out_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    route_dir = out_dir / "route_inference"
    route_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(INFER_SCRIPT),
        "--raw-file",
        str(raw_file),
        "--out-dir",
        str(route_dir),
    ]
    optional_args = [
        ("--metadata", args.metadata),
        ("--folder-label", args.folder_label),
        ("--sample-label", args.sample_label),
        ("--user-sample-description", args.user_sample_description),
    ]
    for flag, value in optional_args:
        if value:
            cmd.extend([flag, str(value)])

    completed = subprocess.run(cmd, check=False, text=True, capture_output=True)
    route_path = route_dir / "analysis_route.json"
    route: dict[str, Any] = {}
    if route_path.exists():
        route = json.loads(route_path.read_text(encoding="utf-8"))
        write_json(out_dir / "analysis_route.json", route)

    return route, {
        "command": cmd,
        "returncode": completed.returncode,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
        "route_path": str(route_path),
    }


def build_blocked_payload(status: str, route: dict[str, Any], stop_reasons: list[str], raw_file: Path, scan_file: Path | None) -> dict[str, Any]:
    return {
        "status": status,
        "continue_allowed": False,
        "raw_file": str(raw_file),
        "raw_scan_file": str(scan_file) if scan_file else "",
        "missing_route_fields": route.get("filename_schema_missing", []),
        "filename_schema_status": route.get("filename_schema_status", "not_available"),
        "filename_schema_conflicts": route.get("filename_schema_conflicts", []),
        "route_stop_reasons": route.get("stop_reasons", []),
        "entry_gate_stop_reasons": stop_reasons,
        "required_user_input": {
            "sample_label_format": "plant_part_anthocyaninstate_polarity_sampleid",
            "example": "bluehoneysuckle_fruit_nonflower_NEG_001",
            "required_fields": [
                "plant_or_sample_prefix",
                "plant_part",
                "anthocyanin_state",
                "polarity",
            ],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Block raw LC-MS/MS analysis until route metadata is explicit.")
    parser.add_argument("--raw-file", required=True, help="Active raw file, for example .wiff.")
    parser.add_argument("--raw-scan-file", help="Required companion for SCIEX .wiff when not named <raw>.scan.")
    parser.add_argument("--metadata", help="Optional qualitative metadata CSV.")
    parser.add_argument("--folder-label", help="Folder/project label used for route parsing.")
    parser.add_argument("--sample-label", help="Structured sample label: plant_part_anthocyaninstate_polarity_sampleid.")
    parser.add_argument("--user-sample-description", help="Plain-language route context supplied by the user.")
    parser.add_argument("--out-dir", required=True, help="Directory for strict entry gate artifacts.")
    parser.add_argument("--screening-only", action="store_true", help="General local MS screening; no botanical route or chemical-state claim.")
    parser.add_argument("--declared-polarity", choices=["POS", "NEG"])
    parser.add_argument("--declared-anthocyanin", choices=["flower", "nonflower", "unknown"])
    parser.add_argument("--declared-plant")
    parser.add_argument("--declared-part")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_file = Path(args.raw_file).expanduser().resolve()
    stop_reasons: list[str] = []
    warnings: list[str] = []

    if not raw_file.is_file():
        stop_reasons.append("raw_file_missing")

    scan_file: Path | None = None
    if raw_file.suffix.lower() == ".wiff":
        scan_file, scan_warnings = resolve_scan_file(raw_file, args.raw_scan_file)
        warnings.extend(scan_warnings)
        if not scan_file or not scan_file.is_file():
            stop_reasons.append("raw_scan_file_missing")

    route: dict[str, Any] = {}
    route_run: dict[str, Any] = {}
    if args.screening_only:
        if not all((args.declared_polarity, args.declared_anthocyanin, args.sample_label, args.declared_plant, args.declared_part)):
            stop_reasons.append("screening_declaration_missing")
        if raw_file.suffix.lower() != ".wiff":
            stop_reasons.append("screening_requires_wiff")
        if scan_file and scan_file.name.lower() != (raw_file.name + ".scan").lower():
            stop_reasons.append("raw_scan_pair_mismatch")
        route = {
            "analysis_profile": "group_ms_match", "route_basis": "user_declared_screening_only",
            "continue_allowed": not stop_reasons, "filename_schema_status": "pass" if not stop_reasons else "blocked",
            "parsed_polarity": args.declared_polarity,
            "parsed_plant_prefix": args.declared_plant,
            "parsed_plant_part": args.declared_part,
            "parsed_flower_state": args.declared_anthocyanin,
            "anthocyanin_state": {"flower": "present", "nonflower": "absent"}.get(args.declared_anthocyanin, "unknown"),
            "exact_identity_confirmed": False, "final_reporting_allowed": False,
            "statement": "Checks raw pair and explicit acquisition polarity only; no botanical or chemical-state inference.",
        }
        write_json(out_dir / "analysis_route.json", route)
    elif "raw_file_missing" not in stop_reasons:
        route, route_run = run_route_inference(args, raw_file, out_dir)
        if route_run.get("returncode") != 0 or not route:
            stop_reasons.append("route_inference_failed")

    if route and route.get("continue_allowed") is not True:
        stop_reasons.append("route_continue_allowed_false")
    if route and route.get("filename_schema_status") != "pass":
        stop_reasons.append("route_metadata_missing_or_conflicting")

    if "raw_scan_file_missing" in stop_reasons:
        status = "blocked_raw_pair_missing"
        exit_code = 3
    elif stop_reasons:
        status = "blocked_route_missing_metadata"
        exit_code = 2
    else:
        status = "pass"
        exit_code = 0

    manifest = {
        "tool": "strict_entry_gate",
        "generated_at_utc": utc_now(),
        "status": status,
        "continue_allowed": status == "pass",
        "raw_file": str(raw_file),
        "raw_file_exists": raw_file.exists(),
        "raw_scan_file": str(scan_file) if scan_file else "",
        "raw_scan_file_exists": bool(scan_file and scan_file.exists()),
        "warnings": warnings,
        "stop_reasons": stop_reasons,
        "route": route,
        "route_inference_run": route_run,
        "next_step_allowed": "raw_qa_conversion" if status == "pass" else "request_missing_route_metadata",
    }
    write_json(out_dir / "strict_entry_gate_manifest.json", manifest)
    if status != "pass":
        write_json(out_dir / f"{status}.json", build_blocked_payload(status, route, stop_reasons, raw_file, scan_file))

    print(json.dumps({"status": status, "continue_allowed": status == "pass", "stop_reasons": stop_reasons}, ensure_ascii=True, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
