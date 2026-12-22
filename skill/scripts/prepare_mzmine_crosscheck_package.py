#!/usr/bin/env python
"""Prepare an auditable MZmine cross-check package without faking a batch file."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare MZmine command/input files and report missing validated batch state.")
    parser.add_argument("--mzmine-console", required=True, type=Path)
    parser.add_argument("--mzml", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--threads", default="auto")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    input_list = args.out_dir / "mzmine_input_files.txt"
    input_list.write_text(str(args.mzml.resolve()) + "\n", encoding="utf-8")
    output_base = args.out_dir / "mzmine_crosscheck"

    version_result = {"returncode": None, "stdout": "", "stderr": ""}
    try:
        proc = subprocess.run(
            [str(args.mzmine_console), "--version"],
            text=True,
            capture_output=True,
            timeout=60,
        )
        version_result = {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    except Exception as exc:
        version_result = {"returncode": -1, "stdout": "", "stderr": str(exc)}

    if args.batch and args.batch.exists():
        command = [
            str(args.mzmine_console.resolve()),
            "--batch",
            str(args.batch.resolve()),
            "--input",
            str(input_list.resolve()),
            "--output",
            str(output_base.resolve()),
            "--threads",
            args.threads,
            "--ignore-parameter-warnings",
        ]
        status = "ready_to_run"
        blocked_reason = ""
    else:
        command = [
            str(args.mzmine_console.resolve()),
            "--batch",
            "<validated_mzmine_batch.xml_or_mzbatch>",
            "--input",
            str(input_list.resolve()),
            "--output",
            str(output_base.resolve()),
            "--threads",
            args.threads,
            "--ignore-parameter-warnings",
        ]
        status = "blocked_missing_validated_batch"
        blocked_reason = "MZmine command line requires a validated batch file exported from MZmine or provided by a trusted workflow. Do not invent module XML."

    ps1 = args.out_dir / "run_mzmine_crosscheck.ps1"
    ps1.write_text("& " + " ".join(f"'{part}'" if " " in part or "\\" in part else part for part in command) + "\n", encoding="utf-8")
    requirements = args.out_dir / "mzmine_batch_requirements.md"
    requirements.write_text(
        "\n".join(
            [
                "# MZmine Cross-Check Batch Requirements",
                "",
                "Use a batch that follows the official LC-MS workflow:",
                "raw data import -> mass detection -> chromatogram building -> feature resolving -> isotope/adduct grouping -> MS2 scan pairing/export -> feature list export.",
                "",
                "Required exported evidence:",
                "- feature list with feature ID, m/z, RT, height/area, RT boundaries",
                "- MS2 pairing or exportable linked MS/MS spectra",
                "- isotope/adduct grouping output if available",
                "- export parameters and software version",
                "",
                "Official references:",
                "- https://mzmine.github.io/mzmine_documentation/workflows/lcmsworkflow/lcms-workflow.html",
                "- https://mzmine.github.io/mzmine_documentation/commandline_tool.html",
                "- https://mzmine.github.io/mzmine_documentation/module_docs/featdet_ms2_scan_pairing/ms2_scan_pairing.html",
                "",
                "Status: " + status,
                "Blocked reason: " + blocked_reason,
            ]
        ),
        encoding="utf-8",
    )
    manifest = {
        "status": status,
        "blocked_reason": blocked_reason,
        "mzmine_console": str(args.mzmine_console),
        "mzml": str(args.mzml),
        "batch": str(args.batch) if args.batch else "",
        "input_list": str(input_list),
        "run_script": str(ps1),
        "requirements": str(requirements),
        "version_check": version_result,
        "command": command,
    }
    (args.out_dir / "mzmine_crosscheck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("status", "blocked_reason", "input_list", "run_script", "requirements")}, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
