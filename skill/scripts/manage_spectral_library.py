#!/usr/bin/env python3
"""Import and inventory local experimental MS/MS libraries with audit metadata."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def number(value: str) -> float | None:
    match = re.search(r"[-+]?\d+(?:\.\d+)?", value or "")
    return float(match.group()) if match else None


def inspect_mgf(path: Path) -> dict[str, Any]:
    spectra = usable = with_name = 0
    polarities = {"POS": 0, "NEG": 0, "unknown": 0}
    meta: dict[str, str] = {}
    peak_count = 0
    in_block = False

    def finish() -> None:
        nonlocal spectra, usable, with_name, meta, peak_count
        spectra += 1
        precursor = number(meta.get("PEPMASS", ""))
        if precursor and peak_count >= 3:
            usable += 1
        if meta.get("NAME") or meta.get("TITLE"):
            with_name += 1
        ion = (meta.get("IONMODE") or meta.get("ION_MODE") or "").lower()
        key = "NEG" if "neg" in ion else "POS" if "pos" in ion else "unknown"
        polarities[key] += 1
        meta = {}
        peak_count = 0

    with path.open(encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            upper = line.upper()
            if upper == "BEGIN IONS":
                in_block = True
                meta, peak_count = {}, 0
            elif upper == "END IONS" and in_block:
                finish()
                in_block = False
            elif in_block and "=" in line:
                key, value = line.split("=", 1)
                meta[key.strip().upper()] = value.strip()
            elif in_block and len(line.split()) >= 2 and number(line.split()[0]) is not None:
                peak_count += 1
    return {"spectra": spectra, "usable_spectra": usable, "named_spectra": with_name, "polarity_counts": polarities}


def convert_msp(source: Path, destination: Path) -> dict[str, Any]:
    blocks: list[tuple[dict[str, str], list[str]]] = []
    meta: dict[str, str] = {}
    peaks: list[str] = []
    reading_peaks = False

    def finish() -> None:
        nonlocal meta, peaks, reading_peaks
        if meta or peaks:
            blocks.append((meta, peaks))
        meta, peaks, reading_peaks = {}, [], False

    with source.open(encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                if reading_peaks:
                    finish()
                continue
            if ":" in line and not reading_peaks:
                key, value = line.split(":", 1)
                meta[key.strip().lower().replace(" ", "_")] = value.strip()
                if key.strip().lower().replace(" ", "_") in {"num_peaks", "num_peaks_"}:
                    reading_peaks = True
                continue
            if reading_peaks:
                for mz, intensity in re.findall(r"(\d+(?:\.\d+)?)\s+([\d.eE+-]+)", line):
                    peaks.append(f"{mz} {intensity}")
    finish()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as handle:
        for index, (item, item_peaks) in enumerate(blocks, 1):
            precursor = next((item.get(key, "") for key in ("precursormz", "precursor_mz", "exactmass", "exact_mass") if item.get(key)), "")
            handle.write("BEGIN IONS\n")
            handle.write(f"TITLE={item.get('name') or f'MSP spectrum {index}'}\n")
            if precursor:
                handle.write(f"PEPMASS={precursor}\n")
            ion = item.get("ion_mode") or item.get("ionmode") or ""
            if ion:
                handle.write(f"IONMODE={ion}\n")
            for key, target in (("formula", "FORMULA"), ("smiles", "SMILES"), ("inchikey", "INCHIKEY")):
                if item.get(key):
                    handle.write(f"{target}={item[key]}\n")
            handle.write("\n".join(item_peaks) + "\nEND IONS\n\n")
    return inspect_mgf(destination)


def write_catalog(library_dir: Path) -> tuple[Path, Path, list[dict[str, Any]]]:
    rows = []
    for path in sorted(library_dir.glob("*.library.json")):
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    fields = [
        "library_id", "source_name", "version", "license_note", "status", "spectra", "usable_spectra",
        "named_spectra", "positive_spectra", "negative_spectra", "unknown_polarity_spectra", "sha256",
        "normalized_mgf", "original_file", "source_url", "source_manifest", "attribution_file", "imported_utc",
    ]
    csv_path = library_dir / "spectral_library_catalog.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    json_path = library_dir / "spectral_library_catalog.json"
    json_path.write_text(json.dumps({"status": "complete_library_catalog", "library_count": len(rows), "libraries": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return csv_path, json_path, rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--import-files", nargs="+", type=Path)
    parser.add_argument("--source-name", default="user_import")
    parser.add_argument("--version", default="unversioned")
    parser.add_argument("--license-note", default="user_must_verify_distribution_rights")
    parser.add_argument("--source-url", default="")
    parser.add_argument("--source-manifest", type=Path)
    parser.add_argument("--attribution-file", type=Path)
    args = parser.parse_args()

    args.library_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    original_dir = args.library_dir / "original"
    imported: list[dict[str, Any]] = []
    duplicates: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for source in args.import_files or []:
        if not source.exists() or source.suffix.lower() not in {".mgf", ".msp"}:
            errors.append({"file": str(source), "error": "missing_or_unsupported_file"})
            continue
        digest = sha256(source)
        library_id = f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', args.source_name).strip('_') or 'library'}-{digest[:12]}"
        normalized = args.library_dir / f"{library_id}.mgf"
        metadata_path = args.library_dir / f"{library_id}.library.json"
        if metadata_path.exists():
            duplicates.append({"file": str(source), "library_id": library_id, "status": "already_present_same_content"})
            continue
        try:
            original_dir.mkdir(parents=True, exist_ok=True)
            original = original_dir / f"{library_id}{source.suffix.lower()}"
            shutil.copy2(source, original)
            provenance_dir = args.library_dir / "provenance" / library_id
            copied_source_manifest = ""
            copied_attribution = ""
            if args.source_manifest and args.source_manifest.exists():
                provenance_dir.mkdir(parents=True, exist_ok=True)
                destination = provenance_dir / args.source_manifest.name
                shutil.copy2(args.source_manifest, destination)
                copied_source_manifest = str(destination)
            if args.attribution_file and args.attribution_file.exists():
                provenance_dir.mkdir(parents=True, exist_ok=True)
                destination = provenance_dir / args.attribution_file.name
                shutil.copy2(args.attribution_file, destination)
                copied_attribution = str(destination)
            if source.suffix.lower() == ".msp":
                stats = convert_msp(source, normalized)
            else:
                shutil.copy2(source, normalized)
                stats = inspect_mgf(normalized)
            if stats["usable_spectra"] <= 0:
                normalized.unlink(missing_ok=True)
                errors.append({"file": str(source), "error": "no_usable_spectra_with_precursor_and_three_fragments"})
                continue
            row = {
                "library_id": library_id,
                "source_name": args.source_name,
                "version": args.version,
                "license_note": args.license_note,
                "status": "complete_validated_local_library",
                "spectra": stats["spectra"],
                "usable_spectra": stats["usable_spectra"],
                "named_spectra": stats["named_spectra"],
                "positive_spectra": stats["polarity_counts"]["POS"],
                "negative_spectra": stats["polarity_counts"]["NEG"],
                "unknown_polarity_spectra": stats["polarity_counts"]["unknown"],
                "sha256": digest,
                "normalized_mgf": str(normalized),
                "original_file": str(original),
                "source_url": args.source_url,
                "source_manifest": copied_source_manifest,
                "attribution_file": copied_attribution,
                "imported_utc": datetime.now(timezone.utc).isoformat(),
            }
            metadata_path.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
            imported.append(row)
        except OSError as exc:
            errors.append({"file": str(source), "error": type(exc).__name__})
    catalog_csv, catalog_json, rows = write_catalog(args.library_dir)
    status = "complete_library_import" if imported and not errors else "usable_partial_library_import" if imported else "complete_duplicate_library_no_overwrite" if duplicates and not errors else "blocked_missing_or_invalid_library_input" if args.import_files else "complete_library_inventory"
    manifest = {
        "status": status,
        "imported_count": len(imported),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "catalog_library_count": len(rows),
        "errors": errors,
        "catalog_csv": str(catalog_csv),
        "catalog_json": str(catalog_json),
        "hard_statement": "Cataloged libraries become evidence only after current feature spectra are matched and merged.",
    }
    (args.out_dir / "spectral_library_import_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    succeeded = not args.import_files or bool(imported) or (bool(duplicates) and not errors)
    return 0 if succeeded else 2


if __name__ == "__main__":
    raise SystemExit(main())
