#!/usr/bin/env python
"""Build a small MGF from discovered feature rows for SIRIUS or review tools."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if name in row and str(row[name]).strip():
            return str(row[name]).strip()
        key = lower.get(name.lower())
        if key and str(row.get(key, "")).strip():
            return str(row[key]).strip()
    return ""


def parse_fragments(text: str) -> list[tuple[float, float]]:
    peaks: list[tuple[float, float]] = []
    for item in text.replace(",", ";").split(";"):
        if ":" not in item:
            continue
        mz_text, intensity_text = item.split(":", 1)
        try:
            peaks.append((float(mz_text.strip()), float(intensity_text.strip())))
        except ValueError:
            continue
    return peaks


def main() -> int:
    parser = argparse.ArgumentParser(description="Build candidate MGF from mgf_all_features.csv and candidate table.")
    parser.add_argument("--features", required=True, type=Path, help="mgf_all_features.csv from discovery.")
    parser.add_argument("--candidates", required=True, type=Path, help="Candidate table with Feature ID/feature_id.")
    parser.add_argument("--out-mgf", required=True, type=Path)
    parser.add_argument("--out-summary", required=True, type=Path)
    parser.add_argument("--ion-type", default="[M-H]-")
    args = parser.parse_args()

    candidate_rows = read_csv(args.candidates)
    candidates_by_id: dict[str, dict[str, str]] = {}
    for row in candidate_rows:
        fid = first(row, ["Feature ID", "feature_id", "peak_id", "id"])
        if fid and fid not in candidates_by_id:
            candidates_by_id[fid] = row
    candidate_ids = list(candidates_by_id)

    feature_rows = read_csv(args.features)
    by_id = {first(row, ["peak_id", "Feature ID", "feature_id", "id"]): row for row in feature_rows}

    written = 0
    missing: list[str] = []
    args.out_mgf.parent.mkdir(parents=True, exist_ok=True)
    with args.out_mgf.open("w", encoding="utf-8", newline="\n") as handle:
        for fid in candidate_ids:
            candidate = candidates_by_id[fid]
            row = by_id.get(fid) or candidate
            if not row:
                missing.append(fid)
                continue
            mz = first(row, ["precursor_mz", "mz", "m/z", "MS (m/z)"])
            rt_min = first(row, ["rt_min", "RT (min)", "RT"])
            fragments = parse_fragments(first(row, ["top_ms2_fragments", "MS2 (m/z)", "fragments"]))
            if not mz or not fragments:
                missing.append(fid)
                continue
            try:
                rt_seconds = float(rt_min) * 60.0
            except ValueError:
                rt_seconds = 0.0
            handle.write("BEGIN IONS\n")
            handle.write(f"TITLE={fid} rt={rt_min} mz={mz}\n")
            handle.write(f"FEATURE_ID={fid}\n")
            handle.write(f"PEPMASS={mz}\n")
            handle.write(f"RTINSECONDS={rt_seconds:.4f}\n")
            handle.write(f"ION={args.ion_type}\n")
            handle.write("CHARGE=-1\n" if args.ion_type.endswith("-") else "CHARGE=1\n")
            for frag_mz, intensity in fragments:
                handle.write(f"{frag_mz:.6f} {intensity:.6g}\n")
            handle.write("END IONS\n\n")
            written += 1

    summary = {
        "features": str(args.features),
        "candidates": str(args.candidates),
        "out_mgf": str(args.out_mgf),
        "candidate_rows": len(candidate_rows),
        "unique_candidate_feature_ids": len(candidate_ids),
        "written_spectra": written,
        "missing_or_unusable_feature_ids": missing,
    }
    args.out_summary.parent.mkdir(parents=True, exist_ok=True)
    args.out_summary.write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0 if written else 2


if __name__ == "__main__":
    raise SystemExit(main())
