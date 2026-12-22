#!/usr/bin/env python
"""Audit same-feature rows that carry multiple tentative names."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], *fields: str) -> str:
    for field in fields:
        value = row.get(field)
        if value not in (None, ""):
            return value
    return ""


def norm(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def feature_id(row: dict[str, str]) -> str:
    return first(row, "feature_id", "Feature ID", "peak_id", "Peak")


def candidate_name(row: dict[str, str]) -> str:
    return first(row, "conservative_identification", "annotation", "Tentative identification", "best_library_compound", "name")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    rows = read_csv(args.input)
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        fid = feature_id(row)
        if fid:
            groups[fid].append(row)

    out_rows: list[dict[str, str]] = []
    for row in rows:
        out = dict(row)
        fid = feature_id(row)
        members = groups.get(fid, [])
        names = sorted({candidate_name(member) for member in members if candidate_name(member)})
        normalized = {norm(name) for name in names}
        if len(normalized) > 1:
            out["same_feature_name_conflict_status"] = "same_feature_multiple_candidate_names"
            out["same_feature_candidate_names"] = "; ".join(names)
            out["same_feature_conflict_note"] = "Do not choose an exact name without diagnostic fragments, DAD/RT/standard, or manual review."
        else:
            out["same_feature_name_conflict_status"] = "no_same_feature_name_conflict"
            out["same_feature_candidate_names"] = "; ".join(names)
            out["same_feature_conflict_note"] = ""
        out_rows.append(out)

    base_fields = list(rows[0].keys()) if rows else []
    extras = [
        "same_feature_name_conflict_status",
        "same_feature_candidate_names",
        "same_feature_conflict_note",
    ]
    write_csv(args.out, out_rows, base_fields + [field for field in extras if field not in base_fields])
    summary = {
        "rows": len(out_rows),
        "same_feature_conflict_counts": dict(Counter(row["same_feature_name_conflict_status"] for row in out_rows)),
        "features_with_conflict": sum(
            1
            for members in groups.values()
            if len({norm(candidate_name(member)) for member in members if candidate_name(member)}) > 1
        ),
    }
    args.out.with_suffix(".summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
