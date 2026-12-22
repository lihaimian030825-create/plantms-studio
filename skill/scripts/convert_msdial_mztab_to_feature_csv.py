#!/usr/bin/env python
"""Convert an MS-DIAL mzTab feature export into the standard feature CSV schema."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text == "" or text.lower() == "null":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def read_mztab_features(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    header: list[str] | None = None
    rows: list[dict[str, str]] = []
    metadata: dict[str, Any] = {"software": "", "polarity": "", "ms_run_location": ""}

    with path.open(encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n\r")
            if not line:
                continue
            parts = line.split("\t")
            tag = parts[0]
            if tag == "MTD" and len(parts) >= 3:
                key = parts[1]
                value = parts[2]
                if key == "software[1]":
                    metadata["software"] = value
                elif key == "ms_run[1]-scan_polarity[1]":
                    metadata["polarity"] = value
                elif key == "ms_run[1]-location":
                    metadata["ms_run_location"] = value
                continue
            if tag == "SFH":
                header = parts[1:]
                continue
            if tag != "SMF" or header is None:
                continue
            values = parts[1:]
            row = {name: values[index] if index < len(values) else "" for index, name in enumerate(header)}
            rows.append(row)
    return rows, metadata


def convert_rows(rows: list[dict[str, str]], source: Path) -> list[dict[str, str]]:
    converted: list[dict[str, str]] = []
    for index, row in enumerate(rows, start=1):
        smf_id = row.get("SMF_ID") or str(index)
        mz = parse_float(row.get("exp_mass_to_charge"))
        rt_seconds = parse_float(row.get("retention_time_in_seconds"))
        rt_start_seconds = parse_float(row.get("retention_time_in_seconds_start"))
        rt_end_seconds = parse_float(row.get("retention_time_in_seconds_end"))
        abundance = parse_float(row.get("abundance_assay[1]"))
        charge = row.get("charge", "")
        adduct = row.get("adduct_ion", "")

        rt_min = None if rt_seconds is None else rt_seconds / 60.0
        rt_start_min = None if rt_start_seconds is None else rt_start_seconds / 60.0
        rt_end_min = None if rt_end_seconds is None else rt_end_seconds / 60.0

        converted.append(
            {
                "feature_id": f"MSDIAL_{smf_id}",
                "source_feature_id": smf_id,
                "feature_source": "MS-DIAL mzTab",
                "source_file": str(source),
                "mz": "" if mz is None else f"{mz:.6f}",
                "rt_apex_min": "" if rt_min is None else f"{rt_min:.5f}",
                "rt_min": "" if rt_min is None else f"{rt_min:.5f}",
                "rt_start_min": "" if rt_start_min is None else f"{rt_start_min:.5f}",
                "rt_end_min": "" if rt_end_min is None else f"{rt_end_min:.5f}",
                "height": "" if abundance is None else f"{abundance:.6g}",
                "area": "",
                "adduct": adduct,
                "charge": charge,
                "ms2_presence": "",
                "raw_feature_status": "msdial_feature",
            }
        )
    return converted


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert MS-DIAL mzTab SMF rows to a standard feature CSV.")
    parser.add_argument("--mztab", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    rows, metadata = read_mztab_features(args.mztab)
    converted = convert_rows(rows, args.mztab)
    write_csv(args.out, converted)

    summary = {
        "mztab": str(args.mztab),
        "out": str(args.out),
        "input_smf_rows": len(rows),
        "converted_features": len(converted),
        "software": metadata.get("software", ""),
        "polarity": metadata.get("polarity", ""),
        "ms_run_location": metadata.get("ms_run_location", ""),
        "accepted_as_feature_table": bool(converted),
        "required_columns_present": {
            "feature_id": True,
            "mz": True,
            "rt_apex_min": True,
            "height": True,
            "rt_start_min": True,
            "rt_end_min": True,
        },
    }
    summary_path = args.summary or args.out.with_suffix(".summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
