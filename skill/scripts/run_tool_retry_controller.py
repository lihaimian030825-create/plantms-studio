#!/usr/bin/env python3
"""Run bounded SIRIUS and MZmine retry sweeps and record the landed route.

This controller is for the gap where a tool exists, or partially exists, but a
single command invocation is too brittle. It tries a small preset sequence and
records the first route that lands usable evidence without claiming success for
blocked or partial routes.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"


def run(command: list[str], log_path: Path, timeout_seconds: int) -> dict:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(command, text=True, capture_output=True, timeout=timeout_seconds)
        stdout = proc.stdout
        stderr = proc.stderr
        returncode = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", errors="replace")
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", errors="replace")
        stderr += f"\nTIMEOUT: command exceeded {timeout_seconds} seconds."
        returncode = 124
        timed_out = True
    log_path.write_text(
        "COMMAND:\n"
        + " ".join(command)
        + "\n\nSTDOUT:\n"
        + stdout
        + "\n\nSTDERR:\n"
        + stderr,
        encoding="utf-8",
        errors="replace",
    )
    return {"command": command, "returncode": returncode, "log": str(log_path), "timed_out": timed_out, "timeout_seconds": timeout_seconds}


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def sirius_login_or_license_block(status: dict) -> str:
    text_parts: list[str] = []
    for key in ("preflight", "run"):
        section = status.get(key)
        if isinstance(section, dict):
            returncode = section.get("returncode")
            if returncode == "blocked_preflight":
                return "SIRIUS login/license/terms preflight failed."
            for field in ("reason", "stdout_tail", "stderr_tail"):
                value = section.get(field)
                if value:
                    text_parts.append(str(value))
    text = "\n".join(text_parts).lower()
    blocked_markers = [
        "no login found",
        "not logged in",
        "login error",
        "no valid refresh token",
        "license",
        "terms",
    ]
    if any(marker in text for marker in blocked_markers):
        return "SIRIUS login/license/terms preflight failed."
    return ""


def discover(root: Path | None, names: list[str]) -> str:
    if root and root.exists():
        for name in names:
            hits = sorted(root.rglob(name))
            if hits:
                return str(hits[0])
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return ""


def count_mgf_spectra(mgf: Path) -> int:
    if not mgf.exists():
        return 0
    text = mgf.read_text(encoding="utf-8", errors="replace")
    return text.upper().count("BEGIN IONS")


def sirius_retry(args: argparse.Namespace, out_dir: Path) -> dict:
    sirius_exe = str(args.sirius_exe) if args.sirius_exe and args.sirius_exe.exists() else discover(args.tools_dir, ["sirius.exe", "sirius.bat", "sirius"])
    if not sirius_exe:
        return {
            "status": "blocked_missing_artifact",
            "selected_route": "sirius_missing",
            "attempts": [],
            "blocking_reason": "SIRIUS executable not found in tools_dir or PATH.",
        }
    if not args.mgf or not args.mgf.exists():
        return {
            "status": "blocked_missing_input",
            "selected_route": "sirius_missing_input",
            "attempts": [],
            "blocking_reason": "MGF input is required for SIRIUS retry routing.",
        }

    mgf_spectra = count_mgf_spectra(args.mgf)
    route_dir = out_dir / "sirius_retry"
    route_dir.mkdir(parents=True, exist_ok=True)
    attempts: list[dict[str, object]] = []
    presets = [
        {"label": "formula_only_richest", "chunked": False, "formula_only": True, "selection_mode": "richest", "max_spectra": min(120, mgf_spectra or 120)},
        {"label": "full_richest", "chunked": False, "formula_only": False, "selection_mode": "richest", "max_spectra": min(80, mgf_spectra or 80)},
        {"label": "chunked_full", "chunked": True, "formula_only": False, "selection_mode": "first", "max_spectra": min(60, mgf_spectra or 60)},
    ]
    selected = "sirius_unresolved"
    selected_reason = "No SIRIUS preset wrote usable summary CSVs."
    selected_status = "blocked_missing_artifact"

    for preset in presets:
        attempt_dir = route_dir / preset["label"]
        attempt_dir.mkdir(parents=True, exist_ok=True)
        if preset["chunked"]:
            cmd = [
                args.python,
                str(SCRIPTS / "run_sirius_chunked_validation.py"),
                "--sirius-exe",
                sirius_exe,
                "--mgf",
                str(args.mgf),
                "--out-dir",
                str(attempt_dir),
                "--profile",
                args.profile,
                "--structure-db",
                args.structure_db,
                "--max-spectra",
                str(preset["max_spectra"]),
                "--chunk-size",
                str(args.sirius_chunk_size),
                "--min-peaks",
                str(args.min_sirius_peaks),
                "--ppm",
                str(args.ppm),
                "--candidates",
                str(args.sirius_candidates),
                "--ion-type",
                args.ion_type,
                "--timeout-minutes",
                str(args.sirius_timeout_minutes),
                "--cores",
                str(args.sirius_cores),
                "--buffer",
                str(args.sirius_buffer),
            ]
            if preset["formula_only"]:
                cmd.append("--formula-only")
        else:
            cmd = [
                args.python,
                str(SCRIPTS / "run_sirius_validation.py"),
                "--sirius-exe",
                sirius_exe,
                "--mgf",
                str(args.mgf),
                "--project",
                str(attempt_dir / "project.sirius"),
                "--summary-dir",
                str(attempt_dir / "summary"),
                "--profile",
                args.profile,
                "--structure-db",
                args.structure_db,
                "--max-spectra",
                str(preset["max_spectra"]),
                "--min-peaks",
                str(args.min_sirius_peaks),
                "--selection-mode",
                str(preset["selection_mode"]),
                "--ppm",
                str(args.ppm),
                "--candidates",
                str(args.sirius_candidates),
                "--ion-type",
                args.ion_type,
                "--timeout-minutes",
                str(args.sirius_timeout_minutes),
                "--cores",
                str(args.sirius_cores),
                "--buffer",
                str(args.sirius_buffer),
            ]
            if preset["formula_only"]:
                cmd.append("--formula-only")
        run_info = run(cmd, attempt_dir / f"{preset['label']}.log", args.command_timeout_seconds)
        summary_found = any((attempt_dir / rel).exists() for rel in ["summary/formula_identifications.csv", "merged_summary/formula_identifications.csv"])
        status_json = read_json(attempt_dir / "summary" / "sirius_validation_status.json")
        if not status_json:
            status_json = read_json(attempt_dir / "sirius_chunked_validation_status.json")
        if run_info.get("timed_out"):
            attempts.append({"label": preset["label"], "status": "blocked_method_or_license", "reason": "SIRIUS retry command timed out.", "run": run_info})
            continue
        block_reason = sirius_login_or_license_block(status_json)
        status = "blocked_missing_artifact"
        reason = "No summary CSV written."
        if block_reason:
            status = "blocked_method_or_license"
            reason = block_reason
            selected = "sirius_login_license_blocked"
            selected_status = status
            selected_reason = reason
            attempts.append({"label": preset["label"], "status": status, "reason": reason, "run": run_info})
            break
        if run_info["returncode"] == 0 and summary_found:
            status = "complete" if not preset["formula_only"] else "usable_partial"
            reason = "SIRIUS wrote summary CSVs."
            selected = preset["label"]
            selected_status = status
            selected_reason = reason
            attempts.append({"label": preset["label"], "status": status, "reason": reason, "run": run_info})
            break
        if run_info["returncode"] == 0:
            status = "blocked_missing_artifact"
            reason = "SIRIUS returned zero but no summary CSV was written."
        attempts.append({"label": preset["label"], "status": status, "reason": reason, "run": run_info})

    return {
        "status": selected_status,
        "selected_route": selected,
        "selected_reason": selected_reason,
        "attempts": attempts,
        "mgf_spectra": mgf_spectra,
    }


def mzmine_retry(args: argparse.Namespace, out_dir: Path) -> dict:
    mzmine_console = discover(args.tools_dir, ["MZmineConsole.exe", "mzmine-console.exe", "mzmine-console.bat", "mzmine_console.exe"])
    if not mzmine_console:
        return {
            "status": "blocked_missing_artifact",
            "selected_route": "mzmine_missing",
            "attempts": [],
            "blocking_reason": "MZmine console executable not found in tools_dir or PATH.",
        }
    if not args.mzml or not args.mzml.exists():
        return {
            "status": "blocked_missing_input",
            "selected_route": "mzmine_missing_input",
            "attempts": [],
            "blocking_reason": "mzML input is required for MZmine retry routing.",
        }

    route_dir = out_dir / "mzmine_retry"
    route_dir.mkdir(parents=True, exist_ok=True)
    attempts: list[dict[str, object]] = []
    presets = [
        {"label": "internal_feature_export_250"},
        {"label": "internal_feature_export_1000"},
        {"label": "crosscheck_package_only", "max_features": 0},
    ]
    selected = "mzmine_unresolved"
    selected_reason = "No MZmine preset wrote usable evidence."
    selected_status = "blocked_missing_artifact"

    for preset in presets:
        attempt_dir = route_dir / preset["label"]
        attempt_dir.mkdir(parents=True, exist_ok=True)
        if preset["label"].startswith("internal_feature_export"):
            cmd = [
                args.python,
                str(SCRIPTS / "run_mzmine_internal_feature_export.py"),
                "--mzml",
                str(args.mzml),
                "--out-csv",
                str(attempt_dir / "mzmine_internal_features.csv"),
                "--work-dir",
                str(attempt_dir / "work"),
            ]
            if args.mzmine_app_dir:
                cmd.extend(["--mzmine-app-dir", str(args.mzmine_app_dir)])
            if args.java:
                cmd.extend(["--java", str(args.java)])
            if args.javac:
                cmd.extend(["--javac", str(args.javac)])
            cmd.extend(["--manifest", str(attempt_dir / "mzmine_internal_feature_export_manifest.json")])
            run_info = run(cmd, attempt_dir / f"{preset['label']}.log", args.command_timeout_seconds)
            if run_info.get("timed_out"):
                attempts.append({"label": preset["label"], "status": "blocked_method_or_license", "reason": "MZmine internal export timed out.", "run": run_info})
                continue
            manifest = read_json(attempt_dir / "mzmine_internal_feature_export_manifest.json")
            if run_info["returncode"] == 0 and manifest.get("status") == "usable_partial":
                attempts.append({"label": preset["label"], "status": "usable_partial", "reason": "internal MZmine feature export landed", "run": run_info})
                selected = preset["label"]
                selected_status = "usable_partial"
                selected_reason = "MZmine internal feature export landed."
                break
            attempts.append({"label": preset["label"], "status": manifest.get("status") or "blocked_missing_artifact", "reason": manifest.get("status") or "MZmine internal export did not land", "run": run_info})
        else:
            cmd = [
                args.python,
                str(SCRIPTS / "prepare_mzmine_crosscheck_package.py"),
                "--mzmine-console",
                mzmine_console,
                "--mzml",
                str(args.mzml),
                "--out-dir",
                str(attempt_dir),
            ]
            run_info = run(cmd, attempt_dir / f"{preset['label']}.log", args.command_timeout_seconds)
            if run_info.get("timed_out"):
                attempts.append({"label": preset["label"], "status": "blocked_method_or_license", "reason": "MZmine cross-check package timed out.", "run": run_info})
                continue
            manifest = read_json(attempt_dir / "mzmine_crosscheck_manifest.json")
            if run_info["returncode"] == 0 and manifest.get("status") == "ready_to_run":
                attempts.append({"label": preset["label"], "status": "usable_partial", "reason": "MZmine cross-check package prepared", "run": run_info})
                selected = preset["label"]
                selected_status = "usable_partial"
                selected_reason = "MZmine cross-check package prepared."
                break
            attempts.append({"label": preset["label"], "status": manifest.get("status") or "blocked_missing_artifact", "reason": manifest.get("blocked_reason") or "MZmine cross-check package did not land", "run": run_info})

    return {
        "status": selected_status,
        "selected_route": selected,
        "selected_reason": selected_reason,
        "attempts": attempts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run bounded retry sweeps for SIRIUS and MZmine.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mgf", type=Path)
    parser.add_argument("--mzml", type=Path)
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--sirius-exe", type=Path)
    parser.add_argument("--skip-sirius", action="store_true", help="Do not retry SIRIUS when current-run evidence already landed.")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--profile", default="qtof")
    parser.add_argument("--structure-db", default="BIO")
    parser.add_argument("--ion-type", default="[M-H]-")
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--sirius-candidates", type=int, default=5)
    parser.add_argument("--sirius-chunk-size", type=int, default=5)
    parser.add_argument("--min-sirius-peaks", type=int, default=4)
    parser.add_argument("--sirius-timeout-minutes", type=int, default=45)
    parser.add_argument("--sirius-cores", type=int, default=1)
    parser.add_argument("--sirius-buffer", type=int, default=1)
    parser.add_argument("--command-timeout-seconds", type=int, default=600)
    parser.add_argument("--mzmine-app-dir", type=Path)
    parser.add_argument("--java", type=Path)
    parser.add_argument("--javac", type=Path)
    args = parser.parse_args()

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    sirius = (
        {
            "status": "not_used_optional",
            "selected_route": "already_landed_upstream",
            "selected_reason": "Current-run SIRIUS evidence already landed before identity assignment.",
            "attempts": [],
        }
        if args.skip_sirius
        else sirius_retry(args, out_dir)
    )
    mzmine = mzmine_retry(args, out_dir)
    summary = {
        "status": "complete" if sirius.get("status") != "blocked_missing_input" or mzmine.get("status") != "blocked_missing_input" else "blocked_missing_input",
        "sirius": sirius,
        "mzmine": mzmine,
        "selected_routes": {
            "sirius": sirius.get("selected_route"),
            "mzmine": mzmine.get("selected_route"),
        },
        "interpretation": "This controller records bounded retry attempts only. It does not collapse partial tool landing into full evidence.",
    }
    (out_dir / "tool_retry_controller.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
