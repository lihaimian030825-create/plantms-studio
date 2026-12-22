#!/usr/bin/env python
"""Score target coverage without allowing loose rescue windows to count as success."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def to_float(value: str | None) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(str(value))
    except ValueError:
        return None


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def classify(row: dict[str, str], max_ppm: float) -> str:
    call = row.get("target_backsearch_call", "")
    ppm = to_float(row.get("ppm_error"))
    if call == "target_not_found":
        return "not_covered"
    if ppm is None:
        return "covered_unscored_ppm"
    if abs(ppm) > max_ppm:
        return "loose_rescue_not_strict_coverage"
    if call == "target_found_raw_exact":
        return "strict_exact_or_synonym"
    if call in {"target_same_family_unresolved", "target_raw_found_diagnostic_ms2_name_unresolved"}:
        return "strict_family_or_ms2_recovered"
    if "rt_shift" in call:
        return "strict_mz_but_rt_shift_review"
    if "conflict" in call:
        return "strict_mz_conflict_review"
    if call == "target_ms1_ms2_without_diagnostic":
        return "strict_mz_ms2_without_diagnostic"
    if call == "target_ms1_only_no_diagnostic_ms2":
        return "strict_ms1_only_review"
    return "strict_review"


def main() -> int:
    parser = argparse.ArgumentParser(description="Score target coverage from target_backsearch_audit.csv.")
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-ppm", type=float, default=10.0)
    parser.add_argument("--target-id-prefix", default="", help="Optional prefix such as MANUAL_ to score a subset.")
    args = parser.parse_args()

    rows = read_csv(args.audit)
    if args.target_id_prefix:
        rows = [row for row in rows if row.get("target_id", "").startswith(args.target_id_prefix)]
    scored: list[dict[str, str]] = []
    for row in rows:
        status = classify(row, args.max_ppm)
        scored.append({**row, "strict_coverage_status": status})

    counts = Counter(row["strict_coverage_status"] for row in scored)
    strict_covered = sum(
        count
        for status, count in counts.items()
        if status.startswith("strict_") or status == "covered_unscored_ppm"
    )
    summary = {
        "targets_scored": len(scored),
        "max_ppm": args.max_ppm,
        "strict_covered_or_review": strict_covered,
        "loose_rescue_not_counted": counts.get("loose_rescue_not_strict_coverage", 0),
        "not_covered": counts.get("not_covered", 0),
        "coverage_counts": dict(counts),
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in scored:
        for key in row:
            if key not in fields:
                fields.append(key)
    with (args.out_dir / "target_coverage_scored.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(scored)
    (args.out_dir / "target_coverage_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
