#!/usr/bin/env python
"""Export GNPS Feature-Based Molecular Networking style inputs from feature-linked evidence."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], delimiter: str = ",") -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if name in row and row[name] not in {"", None}:
            return row[name]
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    return ""


def to_float_text(value: str | None, digits: int = 6) -> str:
    try:
        if value is None or str(value).strip() == "":
            return ""
        return f"{float(str(value).strip()):.{digits}f}"
    except Exception:
        return str(value or "")


def parse_mgf_blocks(path: Path) -> dict[str, str]:
    blocks: dict[str, str] = {}
    current: list[str] = []
    title = ""
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            stripped = line.rstrip("\n")
            if stripped == "BEGIN IONS":
                current = [stripped]
                title = ""
                continue
            if not current:
                continue
            current.append(stripped)
            if stripped.startswith("TITLE="):
                title = stripped[6:]
            if stripped == "END IONS":
                if title:
                    blocks[title] = "\n".join(current) + "\n"
                current = []
                title = ""
    return blocks


def main() -> int:
    parser = argparse.ArgumentParser(description="Export feature table, metadata, and linked MS2 MGF for GNPS FBMN.")
    parser.add_argument("--feature-link-audit", required=True, type=Path)
    parser.add_argument("--mgf", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--sample-name", default="sample_1")
    parser.add_argument("--allowed-link-status", default="clean_ms2_link,ambiguous_ms2_link")
    args = parser.parse_args()

    allowed = {value.strip() for value in args.allowed_link_status.split(",") if value.strip()}
    rows = read_csv(args.feature_link_audit)
    mgf_blocks = parse_mgf_blocks(args.mgf)

    quant_rows: list[dict[str, Any]] = []
    metadata_rows = [{"filename": args.sample_name, "ATTRIBUTE_SampleType": "Sample"}]
    selected_titles: dict[str, str] = {}
    skipped_no_mgf = 0
    skipped_link_status = 0

    for row in rows:
        fid = first(row, ["feature_id"]) or first(row, ["feature_id_audit"])
        mz = first(row, ["mz", "feature_mz"])
        rt = first(row, ["rt_apex_min", "rt_min"])
        height = first(row, ["height", "area"])
        link_status = first(row, ["mgf_link_status"])
        if link_status not in allowed:
            skipped_link_status += 1
            continue
        title = first(row, ["linked_mgf_title"])
        if not title or title not in mgf_blocks:
            skipped_no_mgf += 1
            continue
        quant_rows.append(
            {
                "row ID": fid,
                "row m/z": to_float_text(mz),
                "row retention time": to_float_text(rt),
                args.sample_name: to_float_text(height),
                "feature_id": fid,
                "link_status": link_status,
                "linked_mgf_title": title,
            }
        )
        selected_titles[fid] = title

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "feature_quantification_table.csv", quant_rows)
    write_csv(args.out_dir / "metadata.tsv", metadata_rows, delimiter="\t")

    exported = 0
    with (args.out_dir / "spectra_ms2.mgf").open("w", encoding="utf-8", newline="\n") as handle:
        for row in quant_rows:
            fid = row["feature_id"]
            title = row["linked_mgf_title"]
            block = mgf_blocks[title]
            rewritten: list[str] = []
            inserted = False
            for line in block.splitlines():
                rewritten.append(line)
                if line.startswith("TITLE="):
                    rewritten.append(f"FEATURE_ID={fid}")
                    rewritten.append(f"SCANS={fid}")
                    inserted = True
            if not inserted:
                rewritten.insert(1, f"FEATURE_ID={fid}")
                rewritten.insert(2, f"SCANS={fid}")
            handle.write("\n".join(rewritten) + "\n")
            exported += 1

    manifest = {
        "feature_link_audit": str(args.feature_link_audit),
        "mgf": str(args.mgf),
        "sample_name": args.sample_name,
        "input_rows": len(rows),
        "allowed_link_status": sorted(allowed),
        "quant_rows": len(quant_rows),
        "mgf_spectra_exported": exported,
        "skipped_link_status": skipped_link_status,
        "skipped_no_mgf_block": skipped_no_mgf,
        "outputs": {
            "feature_quantification_table": str(args.out_dir / "feature_quantification_table.csv"),
            "spectra_ms2": str(args.out_dir / "spectra_ms2.mgf"),
            "metadata": str(args.out_dir / "metadata.tsv"),
        },
        "status": "ok" if exported else "no_spectra_exported",
        "limitation": "GNPS online job still requires upload or local workflow execution; this script prepares FBMN-compatible inputs.",
    }
    (args.out_dir / "gnps_fbmN_export_manifest.json").write_text(json.dumps(manifest, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
