#!/usr/bin/env python
"""Validate and filter Q1-only literature evidence records."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


REQUIRED = [
    "compound_or_family",
    "journal",
    "quartile",
    "Q_category",
    "quartile_year",
    "quartile_source",
    "quartile_url",
    "article_title",
    "doi",
    "evidence_use",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def valid_q1(row: dict[str, str]) -> tuple[bool, str]:
    missing = [field for field in REQUIRED if not row.get(field, "").strip()]
    if missing:
        return False, f"missing_required_fields: {';'.join(missing)}"
    if row.get("quartile", "").strip().upper() != "Q1":
        return False, "not_Q1"
    source = row.get("quartile_source", "").strip().lower()
    if source not in {"scimago", "jcr", "journal citation reports", "scimago/jcr"}:
        return False, "quartile_source_not_allowed"
    return True, "valid_q1_literature_evidence"


def main() -> int:
    parser = argparse.ArgumentParser(description="Filter literature evidence to verified Q1 journal records only.")
    parser.add_argument("--literature", required=True, help="Q1 literature evidence CSV.")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    rows = read_csv(Path(args.literature))
    accepted = []
    rejected = []
    for row in rows:
        ok, reason = valid_q1(row)
        out = dict(row)
        out["q1_validation_status"] = reason
        if ok:
            accepted.append(out)
        else:
            rejected.append(out)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else REQUIRED
    if "q1_validation_status" not in fieldnames:
        fieldnames.append("q1_validation_status")

    for name, data in (("q1_literature_accepted.csv", accepted), ("q1_literature_rejected.csv", rejected)):
        with (out_dir / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)

    summary = {
        "input": str(args.literature),
        "accepted_q1_records": len(accepted),
        "rejected_records": len(rejected),
        "rule": "Only records with quartile=Q1 and quartile_source in SCImago/JCR are accepted.",
    }
    (out_dir / "q1_literature_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
