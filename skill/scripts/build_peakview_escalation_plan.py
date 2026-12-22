#!/usr/bin/env python
"""Build an auditable PeakView/vendor escalation plan from surrogate and vendor review evidence."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "feature_id",
        "rt_min",
        "mz",
        "current_bucket",
        "pre_vendor_bucket",
        "surrogate_decision",
        "vendor_review_status",
        "vendor_manual_decision",
        "review_route",
        "coverage_status",
        "review_note",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def bucket(row: dict[str, str]) -> str:
    for key in ("peakview_adjusted_bucket", "final_bucket", "latest_skill_bucket", "pre_peakview_bucket"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def surrogate_decision(row: dict[str, str]) -> str:
    for key in ("peakview_surrogate_decision", "automated_peakview_surrogate_decision"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a PeakView escalation coverage plan.")
    parser.add_argument("--evidence-matrix", required=True, type=Path)
    parser.add_argument("--vendor-review", action="append", default=[], type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    evidence = read_csv(args.evidence_matrix)
    vendor_rows: list[dict[str, str]] = []
    for path in args.vendor_review:
        vendor_rows.extend(read_csv(path))
    vendor_by_feature = {
        (row.get("feature_id") or "").strip(): row
        for row in vendor_rows
        if (row.get("feature_id") or "").strip()
    }

    current_main: list[dict[str, str]] = []
    pre_vendor_main_demoted: list[dict[str, str]] = []
    for row in evidence:
        current = bucket(row)
        pre_vendor = (row.get("latest_skill_bucket") or row.get("pre_peakview_bucket") or row.get("final_bucket") or "").strip()
        if current == "manuscript_main_tentative_limited":
            current_main.append(row)
        if pre_vendor == "manuscript_main_tentative_limited" and current != "manuscript_main_tentative_limited":
            pre_vendor_main_demoted.append(row)

    rows: list[dict[str, Any]] = []
    for row in current_main + pre_vendor_main_demoted:
        fid = (row.get("feature_id") or "").strip()
        vendor = vendor_by_feature.get(fid, {})
        surrogate = surrogate_decision(row)
        current = bucket(row)
        pre_vendor = (row.get("latest_skill_bucket") or row.get("pre_peakview_bucket") or row.get("final_bucket") or "").strip()
        vendor_decision = (vendor.get("manual_decision") or row.get("peakview_manual_decision") or "").strip()
        vendor_status = "reviewed" if vendor or row.get("peakview_review_status") == "reviewed" else "not_reviewed"
        if current == "manuscript_main_tentative_limited" and surrogate == "auto_peakview_surrogate_pass":
            route = "surrogate_full_coverage"
            coverage = "covered_current_main"
            note = "Current manuscript-main row passed automated peak-shape surrogate review."
        elif vendor_status == "reviewed":
            route = "vendor_escalation_reviewed"
            coverage = "covered_escalated_row"
            note = "Borderline or previously main row was reviewed by vendor/PeakView evidence."
        else:
            route = "needs_vendor_escalation"
            coverage = "not_covered"
            note = "Current or previously main row lacks surrogate pass and vendor review."
        rows.append(
            {
                "feature_id": fid,
                "rt_min": row.get("rt_min", ""),
                "mz": row.get("mz", ""),
                "current_bucket": current,
                "pre_vendor_bucket": pre_vendor,
                "surrogate_decision": surrogate,
                "vendor_review_status": vendor_status,
                "vendor_manual_decision": vendor_decision,
                "review_route": route,
                "coverage_status": coverage,
                "review_note": note,
            }
        )

    current_main_covered = sum(1 for row in rows if row["current_bucket"] == "manuscript_main_tentative_limited" and row["coverage_status"] == "covered_current_main")
    escalated_covered = sum(1 for row in rows if row["coverage_status"] == "covered_escalated_row")
    not_covered = [row for row in rows if row["coverage_status"] == "not_covered"]
    summary = {
        "status": "complete_review_plan" if not not_covered and current_main and current_main_covered == len(current_main) else "incomplete_review_plan",
        "evidence_matrix": str(args.evidence_matrix),
        "current_manuscript_main_rows": len(current_main),
        "current_main_surrogate_covered": current_main_covered,
        "pre_vendor_main_demoted_rows": len(pre_vendor_main_demoted),
        "vendor_escalation_reviewed_rows": escalated_covered,
        "not_covered_rows": len(not_covered),
        "rule": "Current main rows must pass surrogate peak review; previously main rows demoted by PeakView/vendor evidence must be vendor reviewed.",
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "peakview_escalation_plan.csv", rows)
    (args.out_dir / "peakview_escalation_plan.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
