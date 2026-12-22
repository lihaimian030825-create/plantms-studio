#!/usr/bin/env python
"""Build a local-only licensed literature MS library outside bundled resources."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from harvest_open_literature_ms_evidence import (
    clean_text,
    deduplicate_rejection_rows,
    normalize_doi,
    normalize_existing_rows_with_rejections,
)


SKILL_DIR = Path(__file__).resolve().parents[1]
BUNDLED_RESOURCES = (SKILL_DIR / "resources").resolve()


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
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


def ensure_private_output_path(out_dir: Path) -> None:
    resolved = out_dir.resolve()
    if resolved == BUNDLED_RESOURCES or BUNDLED_RESOURCES in resolved.parents:
        raise SystemExit("blocked_private_library_output_inside_bundled_resources")
    # Extraction is staging, not a reviewed-library publisher. Never invalidate
    # an existing release's hash by appending unreviewed rows to its active CSV.
    if (resolved / "library_manifest.json").exists():
        raise SystemExit("blocked_published_library_requires_staging_output:" + str(resolved))


def private_row(row: dict[str, str]) -> dict[str, str]:
    updated = dict(row)
    updated.update(
        {
            "source_type": "licensed_user_private_table",
            "distribution_scope": "user_private_local_only",
            "commercial_use_allowed": "false",
            "bundled_distribution_allowed": "false",
            "license": row.get("license", "")
            or "institutional_subscription_access_not_redistributable",
            "evidence_basis": row.get("evidence_basis", "")
            or "user_authorized_browser_table_extraction",
        }
    )
    return updated


def private_evidence_key(row: dict[str, str]) -> str:
    return "|".join(
        [
            normalize_doi(row.get("source_doi", "") or row.get("doi", "")),
            clean_text(row.get("compound_name", "") or row.get("conservative_name", "")).lower(),
            clean_text(row.get("ion_mode", "") or row.get("polarity", "")).upper(),
            clean_text(row.get("precursor_mz", "")),
            clean_text(row.get("diagnostic_ms2", "") or row.get("fragments", "")),
            clean_text(row.get("rt_min", "")),
            clean_text(row.get("table_id", "")),
            clean_text(row.get("table_row_index", "")),
        ]
    )


def merge_unique(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: dict[str, dict[str, str]] = {}
    for row in rows:
        key = private_evidence_key(row)
        if key and key not in merged:
            merged[key] = row
    return list(merged.values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", nargs="+", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    ensure_private_output_path(args.out_dir)
    for path in args.inputs:
        if not path.exists() or not path.is_file():
            raise SystemExit(f"blocked_missing_private_literature_input:{path}")

    output_path = args.out_dir / "private_literature_ms_evidence.csv"
    rejection_path = args.out_dir / "private_literature_ms_rejections.csv"
    prior_rows = read_csv(output_path)
    prior_rejections = read_csv(rejection_path)
    input_rows = [private_row(row) for path in args.inputs for row in read_csv(path)]
    accepted, rejected = normalize_existing_rows_with_rejections(input_rows)
    accepted = [private_row(row) for row in accepted]
    combined = merge_unique(prior_rows + accepted)
    combined_rejections = deduplicate_rejection_rows(prior_rejections + rejected)

    write_csv(output_path, combined)
    write_csv(rejection_path, combined_rejections)
    status_counts = Counter(row.get("precursor_precision_status", "") for row in combined)
    manifest = {
        "schema_version": 1,
        "status": (
            "complete_private_literature_ms_library"
            if combined
            else "usable_partial_no_admitted_private_ms_rows"
        ),
        "input_files": [str(path) for path in args.inputs],
        "input_rows": len(input_rows),
        "accepted_rows_this_run": len(accepted),
        "rejected_rows_this_run": len(rejected),
        "total_private_evidence_rows": len(combined),
        "total_rejection_rows": len(combined_rejections),
        "distinct_dois": len({row.get("doi", "") for row in combined if row.get("doi", "")}),
        "precursor_precision_status_counts": dict(status_counts),
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
        "identity_use": "feature_linked_literature_support_not_confirmation",
        "outputs": {
            "evidence": str(output_path),
            "rejections": str(rejection_path),
        },
        "hard_statement": (
            "Institutionally accessed evidence remains local to the user workspace, is never bundled into "
            "the installer, and supports a candidate only after current precursor, polarity, and MS2 matching."
        ),
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "private_literature_ms_library_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
