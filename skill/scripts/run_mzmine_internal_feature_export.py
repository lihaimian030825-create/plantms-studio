#!/usr/bin/env python3
"""Run a no-GUI MZmine chromatogram-builder feature export.

This wrapper compiles and runs RunMZmineFeatureExport.java against an installed
MZmine 4 app directory. It is a fallback for environments where MZmine Pro
login blocks the normal batch resolver or CSV export modules.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
JAVA_SOURCE = SKILL_DIR / "scripts" / "RunMZmineFeatureExport.java"


def default_project_root() -> Path:
    return Path.cwd().resolve()


def default_mzmine_app_dir(project_root: Path) -> Path:
    return project_root / "tools" / "mzmine" / "app"


def default_java(project_root: Path) -> Path:
    return project_root / "tools" / "mzmine" / "runtime" / "bin" / "java.exe"


def default_javac(project_root: Path) -> Path | str:
    candidates = [
        project_root / "tools" / "sirius" / "sirius" / "runtime" / "bin" / "javac.exe",
        project_root / "tools" / "mzmine" / "runtime" / "bin" / "javac.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    found = shutil.which("javac")
    return found or "javac"


def path_arg(value: str | Path) -> str:
    return str(Path(value))


def run_command(command: list[str], cwd: Path, timeout: int) -> dict:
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


def count_csv_rows(csv_path: Path) -> tuple[int, int, list[str]]:
    if not csv_path.exists():
        return 0, 0, []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            return 0, 0, []
        rows = sum(1 for _ in reader)
    return rows, rows + 1, header


def write_manifest(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compile and run the MZmine 4 internal chromatogram-builder feature export."
    )
    parser.add_argument("--mzml", required=True, help="Input mzML file.")
    parser.add_argument("--out-csv", required=True, help="Output CSV feature table.")
    parser.add_argument(
        "--work-dir",
        help="Working directory for compiled Java classes and logs. Defaults beside --out-csv.",
    )
    parser.add_argument(
        "--mzmine-app-dir",
        help="MZmine app directory containing MZmine jars. Defaults to <cwd>/tools/mzmine/app.",
    )
    parser.add_argument(
        "--java",
        help="Java executable. Defaults to <cwd>/tools/mzmine/runtime/bin/java.exe.",
    )
    parser.add_argument(
        "--javac",
        help="javac executable. Defaults to SIRIUS runtime javac, MZmine runtime javac, then PATH.",
    )
    parser.add_argument(
        "--manifest",
        help="Output JSON manifest. Defaults beside --out-csv as mzmine_internal_feature_export_manifest.json.",
    )
    parser.add_argument("--compile-timeout-seconds", type=int, default=180)
    parser.add_argument("--run-timeout-seconds", type=int, default=7200)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    project_root = default_project_root()
    mzml = Path(args.mzml).resolve()
    out_csv = Path(args.out_csv).resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else out_csv.parent / "mzmine_internal_work"
    mzmine_app_dir = (
        Path(args.mzmine_app_dir).resolve() if args.mzmine_app_dir else default_mzmine_app_dir(project_root)
    )
    java_exe = Path(args.java).resolve() if args.java else default_java(project_root)
    javac_exe = Path(args.javac).resolve() if args.javac else default_javac(project_root)
    manifest_path = (
        Path(args.manifest).resolve()
        if args.manifest
        else out_csv.parent / "mzmine_internal_feature_export_manifest.json"
    )
    classes_dir = work_dir / "classes"
    logs_dir = work_dir / "logs"
    classes_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    manifest = {
        "tool": "MZmine internal chromatogram-builder feature export",
        "status": "not_started",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mzml": str(mzml),
        "out_csv": str(out_csv),
        "work_dir": str(work_dir),
        "mzmine_app_dir": str(mzmine_app_dir),
        "java": str(java_exe),
        "javac": str(javac_exe),
        "java_source": str(JAVA_SOURCE),
        "evidence_role": "usable_partial_feature_detection_crosscheck",
        "limitations": [
            "This fallback exports chromatogram-builder feature rows from MZmine internals.",
            "It does not replace a completed MZmine resolver/deconvolution, alignment, isotope/adduct grouping, or official CSV export.",
            "MS2 scan lists attached to features are screening support only; separate feature-MS2 linkage and EIC gates are still required before manuscript promotion.",
        ],
    }

    missing = []
    if not mzml.exists():
        missing.append(f"mzML not found: {mzml}")
    if not JAVA_SOURCE.exists():
        missing.append(f"Java source not found: {JAVA_SOURCE}")
    if not mzmine_app_dir.exists():
        missing.append(f"MZmine app dir not found: {mzmine_app_dir}")
    if not Path(java_exe).exists() and shutil.which(str(java_exe)) is None:
        missing.append(f"java not found: {java_exe}")
    if not Path(javac_exe).exists() and shutil.which(str(javac_exe)) is None:
        missing.append(f"javac not found: {javac_exe}")
    jar_count = len(list(mzmine_app_dir.glob("*.jar"))) if mzmine_app_dir.exists() else 0
    manifest["mzmine_app_jar_count"] = jar_count
    if jar_count == 0:
        missing.append(f"no jars found in MZmine app dir: {mzmine_app_dir}")
    if missing:
        manifest["status"] = "blocked_missing_input"
        manifest["missing"] = missing
        write_manifest(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 2

    classpath = os.pathsep.join([str(classes_dir), str(mzmine_app_dir / "*")])
    compile_cmd = [
        path_arg(javac_exe),
        "-encoding",
        "UTF-8",
        "-cp",
        str(mzmine_app_dir / "*"),
        "-d",
        str(classes_dir),
        str(JAVA_SOURCE),
    ]
    compile_result = run_command(compile_cmd, work_dir, args.compile_timeout_seconds)
    (logs_dir / "javac_stdout.txt").write_text(compile_result.get("stdout", ""), encoding="utf-8")
    (logs_dir / "javac_stderr.txt").write_text(compile_result.get("stderr", ""), encoding="utf-8")
    manifest["compile"] = {
        key: compile_result[key]
        for key in ("command", "cwd", "started_utc", "returncode", "timed_out")
        if key in compile_result
    }
    if compile_result["timed_out"] or compile_result["returncode"] != 0:
        manifest["status"] = "blocked_compile_failed"
        manifest["compile_logs"] = {
            "stdout": str(logs_dir / "javac_stdout.txt"),
            "stderr": str(logs_dir / "javac_stderr.txt"),
        }
        write_manifest(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 3

    if out_csv.exists():
        out_csv.unlink()

    run_cmd = [
        path_arg(java_exe),
        "--enable-preview",
        "-Xmx8g",
        "-cp",
        classpath,
        "RunMZmineFeatureExport",
        str(mzml),
        str(out_csv),
    ]
    run_result = run_command(run_cmd, work_dir, args.run_timeout_seconds)
    (logs_dir / "java_stdout.txt").write_text(run_result.get("stdout", ""), encoding="utf-8")
    (logs_dir / "java_stderr.txt").write_text(run_result.get("stderr", ""), encoding="utf-8")
    manifest["run"] = {
        key: run_result[key]
        for key in ("command", "cwd", "started_utc", "returncode", "timed_out")
        if key in run_result
    }
    rows, lines, header = count_csv_rows(out_csv)
    manifest["feature_rows"] = rows
    manifest["csv_lines_including_header"] = lines
    manifest["columns"] = header
    manifest["run_logs"] = {
        "stdout": str(logs_dir / "java_stdout.txt"),
        "stderr": str(logs_dir / "java_stderr.txt"),
    }

    if run_result["timed_out"] or run_result["returncode"] != 0:
        manifest["status"] = "blocked_run_failed"
        write_manifest(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 4
    if rows <= 0:
        manifest["status"] = "complete_no_features_exported"
        write_manifest(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 5

    manifest["status"] = "usable_partial"
    manifest["completed_utc"] = datetime.now(timezone.utc).isoformat()
    write_manifest(manifest_path, manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
