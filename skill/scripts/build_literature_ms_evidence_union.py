#!/usr/bin/env python
"""Union bundled commercial literature-MS evidence with local-only private evidence."""

from __future__ import annotations

import argparse
import csv
import json
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from literature_screening_policy import check_library_snapshot


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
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


def text(row: dict[str, str], *names: str) -> str:
    for name in names:
        value = str(row.get(name, "")).strip()
        if value:
            return value
    return ""


def evidence_key(row: dict[str, str]) -> str:
    source_id = text(row, "source_id")
    if source_id:
        return "source_id:" + source_id
    return "|".join(
        [
            text(row, "doi", "source_doi").lower(),
            text(row, "table_id"),
            text(row, "table_row_index"),
            text(row, "compound_name", "conservative_name").lower(),
            text(row, "precursor_mz"),
            text(row, "diagnostic_ms2", "fragments"),
            text(row, "rt_min"),
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundled", required=True, type=Path)
    parser.add_argument("--private", nargs="*", type=Path, default=[])
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    for path in [args.bundled, *args.private]:
        if not path.exists() or not path.is_file():
            raise SystemExit(f"blocked_missing_literature_ms_evidence:{path}")

    check_library_snapshot(args.bundled)
    bundled_rows = read_csv(args.bundled)
    if any(str(row.get("screening_eligible", "")).lower() == "true" for row in bundled_rows):
        check_library_snapshot(args.bundled, require_manifest=True)
    private_rows: list[dict[str, str]] = []
    for path in args.private:
        check_library_snapshot(path)
        input_rows = read_csv(path)
        if any(str(row.get("screening_eligible", "")).lower() == "true" for row in input_rows):
            check_library_snapshot(path, require_manifest=True)
        for row in input_rows:
            if text(row, "distribution_scope") != "user_private_local_only":
                raise SystemExit(f"blocked_private_literature_scope_invalid:{path}")
            if text(row, "bundled_distribution_allowed").lower() not in {"false", "0", "no"}:
                raise SystemExit(f"blocked_private_literature_distribution_flag_invalid:{path}")
            private_rows.append(row)

    combined: dict[str, dict[str, str]] = {}
    bundled_added = 0
    private_added = 0
    duplicates = 0
    for scope, rows in (
        ("bundled_commercial_compatible", bundled_rows),
        ("user_private_local_only", private_rows),
    ):
        for row in rows:
            updated = dict(row)
            updated["distribution_scope"] = scope
            updated["evidence_library_scope"] = scope
            key = evidence_key(updated)
            if key in combined:
                duplicates += 1
                continue
            combined[key] = updated
            if scope == "user_private_local_only":
                private_added += 1
            else:
                bundled_added += 1

    output = args.out_dir / "literature_ms_evidence_union.csv"
    write_csv(output, list(combined.values()))
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    # A run-local union also needs a snapshot for its downstream matching gate.
    (args.out_dir / "library_manifest.json").write_text(
        json.dumps({"schema_version": 1, "sha256": digest,
                    "library_version": "run_union_" + digest[:20],
                    "rows": len(combined), "evidence_review_status": "inherited_per_row_not_promoted"},
                   ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "status": "complete_literature_ms_evidence_union",
        "bundled_input_rows": len(bundled_rows),
        "private_input_rows": len(private_rows),
        "bundled_rows_in_union": bundled_added,
        "private_rows_in_union": private_added,
        "duplicate_rows_excluded": duplicates,
        "total_union_rows": len(combined),
        "private_inputs": [str(path) for path in args.private],
        "output": str(output),
        "hard_statement": (
            "Private subscription evidence is joined only in the user's current local run and is never copied "
            "into bundled resources or treated as confirmation."
        ),
    }
    (args.out_dir / "literature_ms_evidence_union_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
