#!/usr/bin/env python
"""Run or prepare primary LC-MS feature extraction with MS-DIAL and MZmine.

This script only runs external tools when the required method/batch files are
provided. If they are missing, it writes a blocked/prepared status instead of
guessing parameters.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def find_first(names: list[str], tools_dir: Path) -> Path | None:
    for name in names:
        path = shutil.which(name)
        if path:
            return Path(path)
    if tools_dir.exists():
        for name in names:
            hits = list(tools_dir.rglob(name))
            if hits:
                return hits[0]
    return None


def run_command(command: list[str], log_path: Path, timeout_minutes: int) -> dict[str, Any]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout_minutes * 60)
        log_path.write_text(
            "COMMAND:\n"
            + " ".join(command)
            + "\n\nSTDOUT:\n"
            + proc.stdout
            + "\n\nSTDERR:\n"
            + proc.stderr,
            encoding="utf-8",
        )
        return {
            "command": command,
            "returncode": proc.returncode,
            "status": "ok" if proc.returncode == 0 else "failed",
            "log": str(log_path),
        }
    except subprocess.TimeoutExpired as exc:
        log_path.write_text(
            "COMMAND:\n" + " ".join(command) + f"\n\nTIMEOUT after {timeout_minutes} minutes\n{exc}",
            encoding="utf-8",
        )
        return {"command": command, "returncode": None, "status": "timeout", "log": str(log_path)}
    except Exception as exc:
        log_path.write_text("COMMAND:\n" + " ".join(command) + f"\n\nERROR:\n{exc}", encoding="utf-8")
        return {"command": command, "returncode": None, "status": "error", "error": str(exc), "log": str(log_path)}


def collect_outputs(out_dir: Path) -> dict[str, list[str]]:
    patterns = {
        "feature_tables": ["*.csv", "*.txt", "*.tsv", "*.mzTab"],
        "msdial_mdpeak": ["*.mdpeak"],
        "msdial_mdmsp": ["*.mdmsp"],
        "msdial_mdalign": ["*.mdalign"],
        "mzmine_projects": ["*.mzmine"],
        "logs": ["*.log", "*.txt"],
    }
    found: dict[str, list[str]] = {}
    if not out_dir.exists():
        return {key: [] for key in patterns}
    for key, globs in patterns.items():
        rows: list[str] = []
        for pattern in globs:
            rows.extend(str(path) for path in out_dir.rglob(pattern))
        found[key] = sorted(set(rows))
    return found


def msdial_run(args: argparse.Namespace, msdial_exe: Path | None) -> dict[str, Any]:
    out_dir = args.out_dir / "msdial"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not msdial_exe:
        return {"tool": "msdial", "status": "not_found", "reason": "MSDIALCUI.exe not found"}
    if not args.msdial_method:
        return {
            "tool": "msdial",
            "status": "blocked_missing_method",
            "reason": "MS-DIAL console requires an LC-MS method file.",
            "required_args": ["--msdial-method"],
            "exe": str(msdial_exe),
        }
    if not args.input_dir:
        return {
            "tool": "msdial",
            "status": "blocked_missing_input_dir",
            "reason": "MS-DIAL console requires an input folder.",
            "required_args": ["--input-dir"],
            "exe": str(msdial_exe),
        }
    command = [
        str(msdial_exe),
        args.msdial_analysis_type,
        "-i",
        str(args.input_dir),
        "-o",
        str(out_dir),
        "-m",
        str(args.msdial_method),
    ]
    if args.msdial_project:
        command.append("-p")
    if not args.run_msdial:
        return {
            "tool": "msdial",
            "status": "prepared_not_run",
            "command": command,
            "exe": str(msdial_exe),
            "outputs": collect_outputs(out_dir),
        }
    result = run_command(command, out_dir / "msdial_run.log", args.timeout_minutes)
    result.update({"tool": "msdial", "exe": str(msdial_exe), "outputs": collect_outputs(out_dir)})
    return result


def mzmine_run(args: argparse.Namespace, mzmine_exe: Path | None) -> dict[str, Any]:
    out_dir = args.out_dir / "mzmine"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not mzmine_exe:
        return {"tool": "mzmine", "status": "not_found", "reason": "mzmine_console.exe not found"}
    if not args.mzmine_batch:
        return {
            "tool": "mzmine",
            "status": "blocked_missing_batch",
            "reason": "MZmine console requires a validated batch XML.",
            "required_args": ["--mzmine-batch"],
            "exe": str(mzmine_exe),
        }
    command = [str(mzmine_exe), "-batch", str(args.mzmine_batch)]
    if args.mzmine_command_style == "direct":
        command = [str(mzmine_exe), str(args.mzmine_batch)]
    if args.mzmine_input:
        command.extend(["-input", str(args.mzmine_input)])
    elif args.input_dir:
        command.extend(["-input", str(args.input_dir)])
    if args.mzmine_output_base:
        command.extend(["-output", str(args.mzmine_output_base)])
    else:
        command.extend(["-output", str(out_dir / "mzmine_export")])
    if args.mzmine_user:
        command.extend(["-user", str(args.mzmine_user)])
    if not args.run_mzmine:
        return {
            "tool": "mzmine",
            "status": "prepared_not_run",
            "command": command,
            "exe": str(mzmine_exe),
            "outputs": collect_outputs(out_dir),
        }
    result = run_command(command, out_dir / "mzmine_run.log", args.timeout_minutes)
    result.update({"tool": "mzmine", "exe": str(mzmine_exe), "outputs": collect_outputs(out_dir)})
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run or prepare MS-DIAL/MZmine primary feature extraction.")
    parser.add_argument("--input-dir", type=Path, help="Folder containing mzML/raw files for MS-DIAL.")
    parser.add_argument("--mzml", action="append", default=[], type=Path, help="mzML files to document for MZmine/MS-DIAL. Repeatable.")
    parser.add_argument("--tools-dir", type=Path, default=Path("tools"))
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--msdial-method", type=Path, help="MS-DIAL LC-MS method file.")
    parser.add_argument(
        "--msdial-analysis-type",
        default="lcms",
        choices=["lcms", "gcms", "lcmsdda", "lcmsdia"],
        help="MS-DIAL console analysis type. Newer MSDIALCUI builds commonly use lcms/gcms; older MsdialConsoleApp docs use lcmsdda/lcmsdia.",
    )
    parser.add_argument("--mzmine-batch", type=Path, help="Validated MZmine batch XML.")
    parser.add_argument("--run-msdial", action="store_true", help="Actually run MS-DIAL when method/input are present.")
    parser.add_argument("--run-mzmine", action="store_true", help="Actually run MZmine when batch XML is present.")
    parser.add_argument("--msdial-project", action="store_true", help="Ask MS-DIAL to generate a GUI-loadable project.")
    parser.add_argument("--mzmine-input", type=Path, help="Optional MZmine input file/folder/pattern override.")
    parser.add_argument("--mzmine-output-base", type=Path, help="Optional MZmine output base path used by batch variables.")
    parser.add_argument("--mzmine-user", type=Path, help="Optional MZmine user parameter file.")
    parser.add_argument("--mzmine-command-style", choices=["direct", "batch_flag"], default="batch_flag")
    parser.add_argument("--timeout-minutes", type=int, default=180)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    msdial_exe = find_first(["MSDIALCUI.exe", "MsdialConsoleApp.exe"], args.tools_dir)
    mzmine_exe = find_first(["mzmine_console.exe"], args.tools_dir)
    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "input_dir": str(args.input_dir) if args.input_dir else "",
            "mzml": [str(path) for path in args.mzml],
            "tools_dir": str(args.tools_dir),
            "msdial_method": str(args.msdial_method) if args.msdial_method else "",
            "msdial_analysis_type": args.msdial_analysis_type,
            "mzmine_batch": str(args.mzmine_batch) if args.mzmine_batch else "",
            "mzmine_input": str(args.mzmine_input) if args.mzmine_input else "",
            "mzmine_output_base": str(args.mzmine_output_base) if args.mzmine_output_base else "",
            "mzmine_user": str(args.mzmine_user) if args.mzmine_user else "",
        },
        "runs": [msdial_run(args, msdial_exe), mzmine_run(args, mzmine_exe)],
    }
    report["summary"] = {
        "any_feature_table_output": any(run.get("outputs", {}).get("feature_tables") for run in report["runs"]),
        "blocked_tools": [run["tool"] for run in report["runs"] if str(run.get("status", "")).startswith("blocked")],
        "failed_tools": [run["tool"] for run in report["runs"] if run.get("status") in {"failed", "timeout", "error"}],
    }
    (args.out_dir / "primary_feature_extraction_run.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    with (args.out_dir / "primary_feature_extraction_run.md").open("w", encoding="utf-8") as handle:
        handle.write("# Primary Feature Extraction Run\n\n")
        for run in report["runs"]:
            handle.write(f"- {run['tool']}: {run['status']}\n")
            if run.get("reason"):
                handle.write(f"  - reason: {run['reason']}\n")
            if run.get("command"):
                handle.write(f"  - command: {' '.join(run['command'])}\n")
    print(json.dumps(report["summary"], ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
