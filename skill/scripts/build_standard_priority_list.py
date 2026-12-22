#!/usr/bin/env python3
"""Rank compounds that most deserve authentic standard confirmation."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = [
            "priority_score",
            "feature_id",
            "compound_name",
            "current_tier",
            "main_table_value",
            "uncertainty_score",
            "paper_gap_summary",
            "recommended_action",
        ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, Any], names: list[str]) -> str:
    lowered = {str(key).lower().strip(): key for key in row}
    for name in names:
        value = row.get(name)
        if value not in ("", None):
            return str(value).strip()
        key = lowered.get(name.lower())
        if key is not None and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def flag(row: dict[str, str], key: str) -> int:
    try:
        return int(str(row.get(key, "0")).strip() or "0")
    except ValueError:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standard-priority list from paper gap audit.")
    parser.add_argument("--paper-gap-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    rows = []
    for row in read_csv(args.paper_gap_audit):
        if not flag(row, "missing_standard"):
            continue
        tier = first(row, ["current_tier"]).lower()
        main_value = 5 if "main" in tier else 4 if "high_priority" in tier else 2 if "supp" in tier else 1
        uncertainty = (
            3 * flag(row, "missing_standard")
            + 2 * flag(row, "missing_vendor_xic")
            + 2 * flag(row, "isomer_unresolved")
            + flag(row, "missing_dad_pda")
            + flag(row, "missing_blank_qc")
        )
        score = main_value * uncertainty
        rows.append(
            {
                "priority_score": score,
                "feature_id": first(row, ["feature_id"]),
                "compound_name": first(row, ["compound_name"]),
                "current_tier": first(row, ["current_tier"]),
                "main_table_value": main_value,
                "uncertainty_score": uncertainty,
                "paper_gap_summary": first(row, ["paper_gap_summary"]),
                "recommended_action": "run_authentic_standard_same_method_rt_ms2",
            }
        )
    rows.sort(key=lambda item: (-int(item["priority_score"]), str(item["compound_name"])))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / "standard_priority_list.csv"
    write_csv(out_csv, rows)
    summary = {
        "status": "complete_standard_priority_list",
        "priority_rows": len(rows),
        "output": str(out_csv),
    }
    (args.out_dir / "standard_priority_list_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
