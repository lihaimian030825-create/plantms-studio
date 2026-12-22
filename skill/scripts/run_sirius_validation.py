#!/usr/bin/env python
"""Run SIRIUS/CSI:FingerID/CANOPUS on an MGF candidate set.

This script is intentionally conservative: it can subset a large MGF to the
spectra with the richest MS/MS evidence before running cloud-backed SIRIUS
tools, then writes logs and a small status JSON for auditability.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable


def read_mgf_blocks(path: Path) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    in_block = False
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip().upper() == "BEGIN IONS":
                current = [line]
                in_block = True
                continue
            if in_block:
                current.append(line)
                if line.strip().upper() == "END IONS":
                    blocks.append("".join(current))
                    in_block = False
    return blocks


PEAK_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*$")


def block_score(block: str) -> tuple[int, float]:
    peak_count = 0
    total_intensity = 0.0
    for line in block.splitlines():
        match = PEAK_RE.match(line)
        if not match:
            continue
        peak_count += 1
        try:
            total_intensity += float(match.group(2))
        except ValueError:
            pass
    return peak_count, total_intensity


def ensure_ion_type(block: str, ion_type: str) -> str:
    lines = block.splitlines()
    has_ion = any(line.upper().startswith(("ION=", "IONIZATION=", "ADDUCT=")) for line in lines)
    has_charge = any(line.upper().startswith("CHARGE=") for line in lines)
    if has_ion and has_charge:
        return block
    out: list[str] = []
    inserted = False
    for line in lines:
        out.append(line)
        if line.upper().startswith("PEPMASS=") and not inserted:
            if not has_ion:
                out.append(f"ION={ion_type}")
            if not has_charge:
                out.append("CHARGE=-1" if ion_type.endswith("-") else "CHARGE=1")
            inserted = True
    return "\n".join(out) + "\n"


def write_subset_mgf(src: Path, dest: Path, max_spectra: int, min_peaks: int, ion_type: str, selection_mode: str) -> dict:
    blocks = read_mgf_blocks(src)
    scored = []
    for index, block in enumerate(blocks):
        peak_count, intensity = block_score(block)
        if peak_count >= min_peaks:
            scored.append((peak_count, intensity, index, block))

    if selection_mode == "first":
        selected = scored[:max_spectra] if max_spectra > 0 else scored
    elif max_spectra > 0:
        selected = sorted(scored, key=lambda item: (-item[0], -item[1], item[2]))[:max_spectra]
        selected = sorted(selected, key=lambda item: item[2])
    else:
        selected = scored

    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="\n") as handle:
        for _, _, _, block in selected:
            handle.write(ensure_ion_type(block, ion_type))
            if not block.endswith("\n"):
                handle.write("\n")

    return {
        "source_spectra": len(blocks),
        "eligible_spectra": len(scored),
        "written_spectra": len(selected),
        "min_peaks": min_peaks,
        "max_spectra": max_spectra,
        "selection_mode": selection_mode,
    }


FAIL_PATTERNS = (
    "Login ERROR",
    "Not logged in",
    "Not License information found",
    "No valid refresh token",
    "TERMS ERROR",
    "Terms of Service",
    "Bad HTTP Response Code: 403",
    "UnmatchedArgumentException",
    "Unmatched arguments",
    "Unexpected Error",
    "Error When Executing ToolChain",
    "does not exist and will be skipped",
)

WARNING_PATTERNS = (
    "SEVERE",
    "Exception",
    "Failed!",
    "InterruptedIOException",
)


def run_command(command: list[str], timeout_seconds: int, log_dir: Path, label: str) -> dict:
    log_dir.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        command,
        text=True,
        capture_output=True,
        timeout=timeout_seconds,
    )
    (log_dir / f"{label}_stdout.log").write_text(completed.stdout, encoding="utf-8", errors="replace")
    (log_dir / f"{label}_stderr.log").write_text(completed.stderr, encoding="utf-8", errors="replace")
    combined = f"{completed.stdout}\n{completed.stderr}"
    failed_by_log = any(pattern in combined for pattern in FAIL_PATTERNS)
    warning_patterns = [pattern for pattern in WARNING_PATTERNS if pattern in combined]
    return {
        "returncode": completed.returncode,
        "failed_by_log": failed_by_log,
        "warning_patterns": warning_patterns,
        "stdout_tail": completed.stdout[-4000:],
        "stderr_tail": completed.stderr[-4000:],
    }


def list_outputs(paths: Iterable[Path]) -> list[str]:
    found: list[str] = []
    for path in paths:
        if path.is_file():
            found.append(str(path))
        elif path.is_dir():
            found.extend(str(item) for item in path.rglob("*") if item.is_file())
    return sorted(found)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SIRIUS validation on MGF spectra.")
    parser.add_argument("--sirius-exe", required=True, help="Path to sirius.exe.")
    parser.add_argument("--mgf", required=True, help="Input MGF.")
    parser.add_argument("--project", required=True, help="Output .sirius project directory.")
    parser.add_argument("--summary-dir", required=True, help="Directory for SIRIUS summaries.")
    parser.add_argument("--profile", default="qtof", help="SIRIUS instrument profile.")
    parser.add_argument("--structure-db", default="BIO", help="SIRIUS structure database.")
    parser.add_argument("--max-spectra", type=int, default=300, help="0 means run all eligible spectra.")
    parser.add_argument("--min-peaks", type=int, default=4, help="Minimum fragment peaks per spectrum.")
    parser.add_argument("--selection-mode", choices=["richest", "first"], default="richest", help="How to choose spectra for the bounded SIRIUS subset.")
    parser.add_argument("--ppm", type=float, default=10.0, help="MS1/MS2 formula tolerance in ppm.")
    parser.add_argument("--candidates", type=int, default=10, help="Formula candidates per feature.")
    parser.add_argument("--compound-timeout", type=int, default=300, help="Max SIRIUS formula time per compound in seconds.")
    parser.add_argument("--ion-type", default="[M-H]-", help="Ion/adduct to add when MGF blocks lack ion type.")
    parser.add_argument("--timeout-minutes", type=int, default=120, help="Subprocess timeout.")
    parser.add_argument("--cores", type=int, default=2, help="SIRIUS worker threads. Keep low on memory-limited desktops.")
    parser.add_argument("--buffer", type=int, default=2, help="SIRIUS instance buffer. Smaller values save memory.")
    parser.add_argument("--recompute", action="store_true", help="Force recompute existing SIRIUS results.")
    parser.add_argument(
        "--formula-only",
        action="store_true",
        help="Run local SIRIUS formula identification and summaries only. This does not run CSI:FingerID, CANOPUS, or structure search.",
    )
    args = parser.parse_args()

    sirius_exe = Path(args.sirius_exe).resolve()
    mgf = Path(args.mgf).resolve()
    project = Path(args.project).resolve()
    summary_dir = Path(args.summary_dir).resolve()
    log_dir = summary_dir / "logs"

    if not sirius_exe.exists():
        raise SystemExit(f"SIRIUS executable not found: {sirius_exe}")
    if not mgf.exists():
        raise SystemExit(f"MGF not found: {mgf}")

    project.parent.mkdir(parents=True, exist_ok=True)
    summary_dir.mkdir(parents=True, exist_ok=True)
    subset_mgf = summary_dir / f"{mgf.stem}.sirius_subset.mgf"
    subset_stats = write_subset_mgf(mgf, subset_mgf, args.max_spectra, args.min_peaks, args.ion_type, args.selection_mode)

    preflight_command = [str(sirius_exe), "login", "--limits"]
    command = [
        str(sirius_exe),
        "--log",
        "INFO",
        "--cores",
        str(args.cores),
        "--buffer",
        str(args.buffer),
        "-i",
        str(subset_mgf),
        "-o",
        str(project),
    ]
    if args.recompute:
        command.append("--recompute")
    formula_command = [
        "formulas",
        "--profile",
        args.profile,
        "--ppm-max",
        f"{args.ppm}",
        "--ppm-max-ms2",
        f"{args.ppm}",
        "--candidates",
        str(args.candidates),
        "--compound-timeout",
        str(args.compound_timeout),
    ]
    if args.formula_only:
        command.extend(
            formula_command
            + [
                "summaries",
                "--format",
                "csv",
                "--output",
                str(summary_dir),
                "--feature-quality-summary",
            ]
        )
    else:
        command.extend(
            formula_command
            + [
                "fingerprints",
                "classes",
                "structures",
                "--database",
                args.structure_db,
                "summaries",
                "--format",
                "csv",
                "--output",
                str(summary_dir),
                "--feature-quality-summary",
            ]
        )

    status = {
        "sirius_exe": str(sirius_exe),
        "mgf": str(mgf),
        "subset_mgf": str(subset_mgf),
        "project": str(project),
        "summary_dir": str(summary_dir),
        "subset_stats": subset_stats,
        "ion_type": args.ion_type,
        "cores": args.cores,
        "buffer": args.buffer,
        "compound_timeout": args.compound_timeout,
        "formula_only": args.formula_only,
        "preflight_command": preflight_command,
        "command": command,
    }

    try:
        preflight = run_command(preflight_command, 120, log_dir, "preflight_login")
        status["preflight"] = preflight
        if preflight["returncode"] != 0 or (preflight["failed_by_log"] and not args.formula_only):
            status["run"] = {
                "returncode": "blocked_preflight",
                "reason": "SIRIUS login/license/terms preflight failed. Re-login or accept terms before running CSI/CANOPUS.",
            }
        else:
            run_info = run_command(command, args.timeout_minutes * 60, log_dir, "sirius_run")
            status["run"] = run_info
    except subprocess.TimeoutExpired as exc:
        status["run"] = {
            "returncode": "timeout",
            "timeout_minutes": args.timeout_minutes,
            "stdout_tail": (exc.stdout or "")[-4000:] if isinstance(exc.stdout, str) else "",
            "stderr_tail": (exc.stderr or "")[-4000:] if isinstance(exc.stderr, str) else "",
        }
    finally:
        status["outputs"] = list_outputs([summary_dir, project])
        summary_names = {
            "formula_identifications.csv",
            "structure_identifications.csv",
            "canopus_formula_summary.csv",
            "canopus_structure_summary.csv",
        }
        status["summary_csv_found"] = sorted(
            str(Path(path)) for path in status["outputs"] if Path(path).name in summary_names
        )
        if status.get("run", {}).get("returncode") == 0 and not status["summary_csv_found"]:
            status["run"]["returncode"] = "no_summary_output"
            status["run"]["reason"] = "SIRIUS returned zero but no formula/structure/CANOPUS summary CSV was written."
        elif status.get("run", {}).get("returncode") == 0 and status["summary_csv_found"]:
            status["run"]["evidence_status"] = "formula_only_available" if args.formula_only else "available"
        if args.formula_only and status["summary_csv_found"]:
            status["run"]["returncode"] = 0
            status["run"]["failed_by_log"] = False
            status["run"]["evidence_status"] = "formula_only_available"
            status["run"]["limitation"] = "Formula-only SIRIUS output exists; CSI:FingerID, CANOPUS, and structure search were not run."
        (summary_dir / "sirius_validation_status.json").write_text(
            json.dumps(status, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )

    run_status = status.get("run", {})
    if run_status.get("returncode") != 0 or run_status.get("failed_by_log"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
