#!/usr/bin/env python
"""Audit whether PDA/DAD/UV wavelength evidence is present in current raw exports."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


UV_TERMS = [
    "pda",
    "dad",
    "uv",
    "ultraviolet",
    "wavelength",
    "absorbance",
    "photodiode",
    "lambda",
    "λ",
]

MS_ONLY_TERMS = ["ms level", "mass spectrum", "selected ion current", "total ion current"]


def scan_text_file(path: Path, max_bytes: int) -> dict[str, Any]:
    hits: dict[str, int] = {term: 0 for term in UV_TERMS}
    ms_hits: dict[str, int] = {term: 0 for term in MS_ONLY_TERMS}
    total = 0
    try:
        in_binary = False
        with path.open("rb") as handle:
            carry = ""
            while total < max_bytes:
                chunk = handle.read(min(1024 * 1024, max_bytes - total))
                if not chunk:
                    break
                total += len(chunk)
                text = carry + chunk.decode("utf-8", errors="ignore")
                lines = text.splitlines()
                carry = "" if text.endswith(("\n", "\r")) else (lines.pop() if lines else "")
                cleaned_lines: list[str] = []
                for line in lines:
                    low = line.lower()
                    if "<binary" in low:
                        in_binary = True
                    if not in_binary:
                        cleaned_lines.append(low)
                    if "</binary>" in low:
                        in_binary = False
                cleaned = "\n".join(cleaned_lines)
                for term in UV_TERMS:
                    hits[term] += cleaned.count(term)
                for term in MS_ONLY_TERMS:
                    ms_hits[term] += cleaned.count(term)
    except Exception as exc:
        return {"file": str(path), "status": "read_error", "error": str(exc)}
    uv_total = sum(hits.values())
    ms_total = sum(ms_hits.values())
    return {
        "file": str(path),
        "status": "scanned",
        "bytes_scanned": total,
        "uv_keyword_hits": uv_total,
        "ms_keyword_hits": ms_total,
        "uv_hit_terms": ";".join(term for term, count in hits.items() if count),
    }


def extension_hint(path: Path) -> str:
    suffix = path.suffix.lower()
    name = path.name.lower()
    if any(term in name for term in ("pda", "dad", "uv", "lambda", "wavelength")):
        return "filename_suggests_uv"
    if suffix in {".cdf", ".uv", ".txt", ".csv", ".tsv", ".xlsx"} and any(term in name for term in ("dad", "pda", "uv")):
        return "possible_pda_dad_export"
    if suffix in {".mzml", ".mzxml", ".mgf", ".wiff", ".scan"}:
        return "mass_spectrometry_file"
    return "unknown"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check whether PDA/DAD/UV evidence is available in the current analysis files.")
    parser.add_argument("--analysis-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-bytes-per-file", type=int, default=50_000_000)
    args = parser.parse_args()

    candidates: list[Path] = []
    for pattern in ("*.mzML", "*.mzml", "*.mzXML", "*.cdf", "*.txt", "*.csv", "*.tsv", "*.xml", "*.wiff"):
        for path in args.analysis_dir.rglob(pattern):
            lowered_parts = {part.lower() for part in path.parts}
            if any(part.startswith("pda_dad_availability") for part in lowered_parts):
                continue
            candidates.append(path)
    rows: list[dict[str, Any]] = []
    for path in sorted(set(candidates)):
        hint = extension_hint(path)
        row: dict[str, Any] = {"file": str(path), "extension_hint": hint, "size_bytes": path.stat().st_size}
        if path.suffix.lower() in {".mzml", ".mzxml", ".xml", ".txt", ".csv", ".tsv"} or hint == "filename_suggests_uv":
            row.update(scan_text_file(path, args.max_bytes_per_file))
        else:
            row.update({"status": "not_text_scanned", "uv_keyword_hits": "", "uv_hit_terms": ""})
        rows.append(row)

    uv_files = [
        row
        for row in rows
        if row.get("extension_hint") in {"filename_suggests_uv", "possible_pda_dad_export"}
        or (
            str(row.get("file", "")).lower().endswith((".mzml", ".mzxml", ".xml"))
            and str(row.get("uv_keyword_hits", "")).isdigit()
            and int(str(row.get("uv_keyword_hits", "0"))) > 0
        )
    ]
    mzml_uv_hits = [
        row
        for row in rows
        if str(row.get("file", "")).lower().endswith((".mzml", ".mzxml"))
        and str(row.get("uv_keyword_hits", "")).isdigit()
        and int(str(row.get("uv_keyword_hits", "0"))) > 0
    ]
    if uv_files and mzml_uv_hits:
        status = "pda_dad_possible_in_exports_review_required"
        blocked_claims: list[str] = []
        next_action = "Extract wavelength traces from UV/PDA/DAD export and merge lambda max by feature RT."
    elif uv_files:
        status = "possible_pda_dad_file_found_not_merged"
        blocked_claims = ["lambda_max_not_merged"]
        next_action = "Parse the suspected PDA/DAD file and map wavelength maxima to feature RT."
    else:
        status = "no_pda_dad_uv_channel_detected"
        blocked_claims = ["lambda_max_unavailable_from_current_files"]
        next_action = "Provide vendor PDA/DAD export if lambda max is required; MS-only raw files cannot generate UV lambda max."

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "pda_dad_availability_audit.csv", rows)
    summary = {
        "analysis_dir": str(args.analysis_dir),
        "files_checked": len(rows),
        "possible_uv_files": len(uv_files),
        "mzml_uv_keyword_files": len(mzml_uv_hits),
        "status": status,
        "blocked_claims": blocked_claims,
        "next_action": next_action,
    }
    (args.out_dir / "pda_dad_availability_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
