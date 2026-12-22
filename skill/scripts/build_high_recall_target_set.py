#!/usr/bin/env python
"""Build a high-recall target set from plant literature and manual targets."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path


NAME_COLUMNS = [
    "compound",
    "paper_compound",
    "reference_name",
    "compound_or_family",
    "conservative_name",
    "possible_exact_name",
    "Tentative identification",
    "annotation",
    "name",
]
MZ_COLUMNS = ["target_mz", "target_precursor_mz", "precursor_mz", "precursor_mz", "reference_observed_mz", "reference_expected_mz", "MS (m/z)", "Exact mass (m/z)"]
RT_COLUMNS = ["target_rt", "target_rt_min", "rt_min", "reference_rt", "RT (min)", "retention_time"]
DIAG_COLUMNS = ["diagnostic_fragments", "target_diagnostic_fragments", "diagnostic_ms2", "reference_ms2", "MS2 (m/z)"]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], columns: list[str]) -> str:
    for column in columns:
        value = row.get(column)
        if value not in (None, ""):
            return str(value).strip()
    lower = {key.lower().strip(): key for key in row}
    for column in columns:
        key = lower.get(column.lower())
        if key and row.get(key) not in (None, ""):
            return str(row[key]).strip()
    return ""


def clean_number(value: str) -> str:
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    return match.group(0) if match else ""


def normalize_key(name: str, polarity: str, mz: str) -> tuple[str, str, str]:
    text = re.sub(r"[^a-zA-Z0-9]+", " ", name.lower()).strip()
    return (" ".join(text.split()), polarity.upper(), mz)


def slug(value: str, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "_", str(value or "").strip()).strip("_")
    return text[:80] or fallback


def standardize(row: dict[str, str], source_file: Path, index: int) -> dict[str, str]:
    possible = first(row, ["possible_exact_name"])
    conservative = first(row, ["conservative_name", "compound_or_family", "reference_name", "compound", "paper_compound"])
    name = conservative or possible or first(row, NAME_COLUMNS)
    polarity = first(row, ["polarity", "ion_mode", "Polarity"]).upper()
    if polarity == "POSITIVE":
        polarity = "POS"
    if polarity == "NEGATIVE":
        polarity = "NEG"
    mz = clean_number(first(row, MZ_COLUMNS))
    rt = clean_number(first(row, RT_COLUMNS))
    diagnostics = first(row, DIAG_COLUMNS)
    source_id = first(row, ["source_id", "target_id", "id"]) or f"{source_file.stem}_{index + 1:04d}"
    target_id = "_".join(
        [
            slug(source_id, f"{source_file.stem}_{index + 1:04d}"),
            slug(name, "target"),
            slug(mz.replace(".", "p"), "nomz"),
        ]
    )
    source_type = first(row, ["source_type", "evidence_basis"]) or source_file.stem
    return {
        "target_id": target_id,
        "source_target_group_id": source_id,
        "compound": name,
        "possible_exact_name": possible,
        "polarity": polarity,
        "adduct": first(row, ["adduct", "ion_form"]),
        "target_mz": mz,
        "target_rt_min": rt,
        "diagnostic_fragments": diagnostics,
        "neutral_loss": first(row, ["neutral_loss"]),
        "plant_rule_package": first(row, ["plant_rule_package"]),
        "plant_part": first(row, ["plant_part", "tissue"]),
        "source_file": str(source_file),
        "source_type": source_type,
        "source_doi": first(row, ["source_doi", "doi"]),
        "notes": first(row, ["notes"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Union literature/manual target CSV files into a high-recall target set.")
    parser.add_argument("--inputs", nargs="+", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--require-mz", action="store_true", help="Drop rows without searchable precursor m/z.")
    args = parser.parse_args()

    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    skipped = 0
    for path in args.inputs:
        if not path.exists():
            skipped += 1
            continue
        for idx, row in enumerate(read_csv(path)):
            std = standardize(row, path, idx)
            if args.require_mz and not std["target_mz"]:
                skipped += 1
                continue
            key = normalize_key(std["compound"], std["polarity"], std["target_mz"])
            if key in seen:
                continue
            seen.add(key)
            rows.append(std)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / "high_recall_targets.csv"
    fields = [
        "target_id",
        "source_target_group_id",
        "compound",
        "possible_exact_name",
        "polarity",
        "adduct",
        "target_mz",
        "target_rt_min",
        "diagnostic_fragments",
        "neutral_loss",
        "plant_rule_package",
        "plant_part",
        "source_file",
        "source_type",
        "source_doi",
        "notes",
    ]
    with out_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "input_files": [str(path) for path in args.inputs],
        "target_rows": len(rows),
        "skipped_rows_or_missing_files": skipped,
        "out": str(out_csv),
    }
    (args.out_dir / "high_recall_targets_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
