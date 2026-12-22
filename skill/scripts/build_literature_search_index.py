#!/usr/bin/env python
"""Build a local SQLite index for fast literature MS evidence retrieval."""

from __future__ import annotations

import argparse
import csv
from collections import Counter
import hashlib
import json
import re
import sqlite3
from pathlib import Path


def clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def floats(value: str) -> list[float]:
    result: list[float] = []
    for token in re.split(r"[;,|/\s]+", clean(value)):
        try:
            number = float(token)
        except ValueError:
            continue
        if number > 0:
            result.append(number)
    return sorted(set(result))


def normalize_doi(value: object) -> str:
    text = clean(value).lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    return text.rstrip(".,;)")


def admit_row(row: dict[str, str]) -> tuple[dict[str, object] | None, str]:
    name = clean(row.get("compound_name", ""))
    doi = normalize_doi(row.get("doi", "") or row.get("source_doi", ""))
    if not name:
        return None, "missing_compound_name"
    if not re.match(r"^10\.\d{4,9}/\S+$", doi):
        return None, "missing_or_invalid_doi"
    try:
        precursor = float(clean(row.get("precursor_mz", "")))
    except ValueError:
        return None, "missing_or_invalid_precursor_mz"
    if precursor <= 0:
        return None, "missing_or_invalid_precursor_mz"
    fragments = floats(row.get("diagnostic_ms2", "") or row.get("fragments", ""))
    fragments = [value for value in fragments if value < precursor]
    if not fragments:
        return None, "missing_lower_mass_ms2_product_ion"
    return {
        "name": name,
        "doi": doi,
        "precursor": precursor,
        "fragments": fragments,
    }, ""


def write_rejections(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("source_row_number", "doi", "compound_name", "precursor_mz", "diagnostic_ms2", "reason"),
        )
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--out-db", required=True, type=Path)
    args = parser.parse_args()
    rows = list(csv.DictReader(args.evidence.open(newline="", encoding="utf-8-sig", errors="replace")))
    args.out_db.parent.mkdir(parents=True, exist_ok=True)
    if args.out_db.exists():
        args.out_db.unlink()
    db = sqlite3.connect(args.out_db)
    try:
        db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE evidence (
              evidence_id INTEGER PRIMARY KEY,
              doi TEXT NOT NULL,
              compound_name TEXT NOT NULL,
              precursor_mz REAL,
              formula TEXT,
              ion_mode TEXT,
              adduct TEXT,
              rt_min REAL,
              diagnostic_ms2 TEXT,
              source_location TEXT,
              source_file TEXT,
              extraction_model TEXT,
              distribution_scope TEXT
            );
            CREATE TABLE fragment_ions (
              evidence_id INTEGER NOT NULL,
              fragment_mz REAL NOT NULL,
              FOREIGN KEY (evidence_id) REFERENCES evidence(evidence_id)
            );
            CREATE VIRTUAL TABLE evidence_fts USING fts5(
              compound_name, formula, doi, diagnostic_ms2, source_location,
              content='evidence', content_rowid='evidence_id'
            );
            CREATE INDEX idx_evidence_precursor ON evidence(precursor_mz, ion_mode, adduct);
            CREATE INDEX idx_evidence_formula ON evidence(formula);
            CREATE INDEX idx_fragment_mz ON fragment_ions(fragment_mz);
            """
        )
        insert_evidence = db.cursor()
        insert_fragment = db.cursor()
        rejections: list[dict[str, str]] = []
        rejection_counts: Counter[str] = Counter()
        for row_number, row in enumerate(rows, start=2):
            admitted, reason = admit_row(row)
            if admitted is None:
                rejection_counts[reason] += 1
                rejections.append(
                    {
                        "source_row_number": str(row_number),
                        "doi": normalize_doi(row.get("doi", "") or row.get("source_doi", "")),
                        "compound_name": clean(row.get("compound_name", "")),
                        "precursor_mz": clean(row.get("precursor_mz", "")),
                        "diagnostic_ms2": clean(row.get("diagnostic_ms2", "") or row.get("fragments", "")),
                        "reason": reason,
                    }
                )
                continue
            name = str(admitted["name"])
            doi = str(admitted["doi"])
            precursor = float(admitted["precursor"])
            fragments = list(admitted["fragments"])
            try:
                rt = float(clean(row.get("rt_min", "")))
            except ValueError:
                rt = None
            insert_evidence.execute(
                "INSERT INTO evidence(doi,compound_name,precursor_mz,formula,ion_mode,adduct,rt_min,diagnostic_ms2,source_location,source_file,extraction_model,distribution_scope) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (doi, name, precursor, clean(row.get("formula", "")), clean(row.get("ion_mode", "")), clean(row.get("adduct", "")), rt, clean(row.get("diagnostic_ms2", "")), clean(row.get("source_location", "")), clean(row.get("source_file", "")), clean(row.get("extraction_model", "")), clean(row.get("distribution_scope", ""))),
            )
            evidence_id = int(insert_evidence.lastrowid)
            for fragment in fragments:
                insert_fragment.execute("INSERT INTO fragment_ions(evidence_id,fragment_mz) VALUES(?,?)", (evidence_id, fragment))
        db.execute("INSERT INTO evidence_fts(evidence_fts) VALUES('rebuild')")
        db.commit()
        digest = hashlib.sha256(args.evidence.read_bytes()).hexdigest()
        rejection_path = args.out_db.with_suffix(".rejections.csv")
        write_rejections(rejection_path, rejections)
        manifest = {
            "status": "complete_literature_search_index",
            "source_evidence": str(args.evidence),
            "source_sha256": digest,
            "source_rows_read": len(rows),
            "evidence_rows_indexed": db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0],
            "fragment_rows_indexed": db.execute("SELECT COUNT(*) FROM fragment_ions").fetchone()[0],
            "four_field_gate": "compound_name + precursor_mz + lower-mass MS2 product ion + valid DOI",
            "rejected_rows": len(rejections),
            "rejection_reason_counts": dict(sorted(rejection_counts.items())),
            "rejection_audit": str(rejection_path),
            "index_tables": ["evidence", "fragment_ions", "evidence_fts"],
            "hard_statement": "This index accelerates candidate retrieval; it does not promote names or replace feature/MS1-MS2 evidence gates.",
        }
        manifest_path = args.out_db.with_suffix(".manifest.json")
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(manifest, ensure_ascii=True, indent=2))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
