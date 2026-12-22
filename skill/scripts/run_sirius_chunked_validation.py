#!/usr/bin/env python
"""Run SIRIUS in small low-memory chunks and merge auditable summary CSVs."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

import run_sirius_validation as sirius_base


SUMMARY_FILES = [
    "formula_identifications.csv",
    "structure_identifications.csv",
    "canopus_formula_summary.csv",
    "canopus_structure_summary.csv",
    "denovo_structure_identifications.csv",
    "spectral_matches.csv",
    "spectral_matches_analog.csv",
    "feature_quality.csv",
]


def write_mgf(path: Path, blocks: list[str], ion_type: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for block in blocks:
            handle.write(sirius_base.ensure_ion_type(block, ion_type))
            if not block.endswith("\n"):
                handle.write("\n")


def select_blocks(mgf: Path, max_spectra: int, min_peaks: int) -> tuple[list[str], dict[str, int]]:
    blocks = sirius_base.read_mgf_blocks(mgf)
    scored = []
    for index, block in enumerate(blocks):
        peak_count, intensity = sirius_base.block_score(block)
        if peak_count >= min_peaks:
            scored.append((peak_count, intensity, index, block))
    if max_spectra > 0:
        selected = sorted(scored, key=lambda item: (-item[0], -item[1], item[2]))[:max_spectra]
        selected = sorted(selected, key=lambda item: item[2])
    else:
        selected = scored
    return [item[3] for item in selected], {
        "source_spectra": len(blocks),
        "eligible_spectra": len(scored),
        "selected_spectra": len(selected),
    }


def merge_csvs(chunk_summary_dirs: list[Path], merged_dir: Path) -> dict[str, int]:
    merged_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for filename in SUMMARY_FILES:
        rows: list[dict[str, str]] = []
        fieldnames: list[str] = []
        for chunk_dir in chunk_summary_dirs:
            src = chunk_dir / filename
            if not src.exists():
                continue
            with src.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                reader = csv.DictReader(handle)
                for field in ["source_chunk", "source_summary_dir", *(reader.fieldnames or [])]:
                    if field not in fieldnames:
                        fieldnames.append(field)
                for row in reader:
                    row = dict(row)
                    row["source_chunk"] = chunk_dir.name
                    row["source_summary_dir"] = str(chunk_dir)
                    rows.append(row)
        if not rows:
            continue
        out = merged_dir / filename
        with out.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        counts[filename] = len(rows)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SIRIUS validation in low-memory chunks.")
    parser.add_argument("--sirius-exe", required=True)
    parser.add_argument("--mgf", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--profile", default="qtof")
    parser.add_argument("--structure-db", default="BIO")
    parser.add_argument("--max-spectra", type=int, default=60, help="0 means all eligible spectra.")
    parser.add_argument("--chunk-size", type=int, default=5)
    parser.add_argument("--min-peaks", type=int, default=4)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--candidates", type=int, default=5)
    parser.add_argument("--ion-type", default="[M-H]-")
    parser.add_argument("--timeout-minutes", type=int, default=45)
    parser.add_argument("--cores", type=int, default=1)
    parser.add_argument("--buffer", type=int, default=1)
    parser.add_argument("--recompute", action="store_true")
    args = parser.parse_args()

    mgf = args.mgf.resolve()
    out_dir = args.out_dir.resolve()
    sirius_exe = str(Path(args.sirius_exe).resolve())
    selected, selection_stats = select_blocks(mgf, args.max_spectra, args.min_peaks)
    out_dir.mkdir(parents=True, exist_ok=True)

    status: dict[str, object] = {
        "mgf": str(mgf),
        "out_dir": str(out_dir),
        "selection_stats": selection_stats,
        "chunk_size": args.chunk_size,
        "chunks": [],
    }
    chunk_summary_dirs: list[Path] = []
    script = Path(__file__).with_name("run_sirius_validation.py")
    success_count = 0

    for chunk_index, start in enumerate(range(0, len(selected), args.chunk_size), start=1):
        chunk_blocks = selected[start : start + args.chunk_size]
        chunk_name = f"chunk_{chunk_index:03d}"
        chunk_dir = out_dir / chunk_name
        chunk_dir.mkdir(parents=True, exist_ok=True)
        chunk_mgf = chunk_dir / f"{mgf.stem}_{chunk_name}.mgf"
        project = chunk_dir / f"{mgf.stem}_{chunk_name}.sirius"
        summary_dir = chunk_dir / "summary"
        write_mgf(chunk_mgf, chunk_blocks, args.ion_type)
        cmd = [
            sys.executable,
            str(script),
            "--sirius-exe",
            sirius_exe,
            "--mgf",
            str(chunk_mgf),
            "--project",
            str(project),
            "--summary-dir",
            str(summary_dir),
            "--profile",
            args.profile,
            "--structure-db",
            args.structure_db,
            "--max-spectra",
            "0",
            "--min-peaks",
            str(args.min_peaks),
            "--ppm",
            str(args.ppm),
            "--candidates",
            str(args.candidates),
            "--ion-type",
            args.ion_type,
            "--timeout-minutes",
            str(args.timeout_minutes),
            "--cores",
            str(args.cores),
            "--buffer",
            str(args.buffer),
        ]
        if args.recompute:
            cmd.append("--recompute")
        completed = subprocess.run(cmd, text=True, capture_output=True)
        (chunk_dir / "chunk_stdout.log").write_text(completed.stdout, encoding="utf-8", errors="replace")
        (chunk_dir / "chunk_stderr.log").write_text(completed.stderr, encoding="utf-8", errors="replace")
        chunk_info = {
            "chunk": chunk_name,
            "spectra": len(chunk_blocks),
            "mgf": str(chunk_mgf),
            "summary_dir": str(summary_dir),
            "returncode": completed.returncode,
        }
        status["chunks"].append(chunk_info)
        if completed.returncode == 0:
            success_count += 1
            chunk_summary_dirs.append(summary_dir)

    merged_dir = out_dir / "merged_summary"
    merge_counts = merge_csvs(chunk_summary_dirs, merged_dir)
    status["successful_chunks"] = success_count
    status["failed_chunks"] = len(status["chunks"]) - success_count
    status["merged_summary_dir"] = str(merged_dir)
    status["merge_counts"] = merge_counts
    status["status"] = "available" if merge_counts else "no_summary_output"
    (out_dir / "sirius_chunked_validation_status.json").write_text(
        json.dumps(status, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(status, ensure_ascii=True, indent=2))
    return 0 if merge_counts else 2


if __name__ == "__main__":
    raise SystemExit(main())
