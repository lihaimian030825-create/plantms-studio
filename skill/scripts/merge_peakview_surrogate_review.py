#!/usr/bin/env python
"""Merge automated PeakView-surrogate review into an evidence matrix.

This script is intentionally conservative. The surrogate review is based on
mzML-derived EIC metrics rather than vendor PeakView/SCIEX OS exports, so it can
demote weak rows and document peak support, but it cannot promote rows to Level 1
or create vendor/manual confirmation.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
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
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    return ""


def index_by_feature_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    indexed: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = first(row, ["feature_id", "Feature ID", "feature_id_audit"])
        if feature_id:
            indexed[feature_id] = row
    return indexed


def apply_surrogate_bucket(current_bucket: str, decision: str) -> tuple[str, str]:
    decision = (decision or "").strip().lower()
    current_bucket = current_bucket or ""
    if decision == "auto_demote_or_do_not_report":
        if current_bucket == "manuscript_main_tentative":
            return "supplementary_high_priority_review", "surrogate_demoted_main_to_review"
        return current_bucket, "surrogate_flags_demote_or_do_not_report"
    if decision == "auto_review_only":
        if current_bucket == "manuscript_main_tentative":
            return "supplementary_high_priority_review", "surrogate_review_only_demoted_main"
        return current_bucket, "surrogate_review_only_no_promotion"
    if decision == "auto_peakview_surrogate_pass":
        return current_bucket, "surrogate_peak_shape_pass_no_promotion"
    return current_bucket, "surrogate_not_reviewed"


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge automated PeakView-surrogate review into candidates.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--surrogate-review", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    reviews = index_by_feature_id(read_csv(args.surrogate_review))
    rows: list[dict[str, Any]] = []
    decision_counts: Counter[str] = Counter()
    adjusted_counts: Counter[str] = Counter()
    matched = 0

    for row in candidates:
        out = dict(row)
        feature_id = first(row, ["feature_id", "Feature ID", "feature_id_audit"])
        review = reviews.get(feature_id)
        current_bucket = first(row, ["final_bucket", "latest_skill_bucket", "Evidence status"])
        out["pre_peakview_surrogate_bucket"] = current_bucket
        if review:
            matched += 1
            decision = first(review, ["automated_peakview_surrogate_decision"])
            new_bucket, action = apply_surrogate_bucket(current_bucket, decision)
            out["peakview_surrogate_review_status"] = "reviewed"
            out["peakview_surrogate_decision"] = decision
            out["peakview_surrogate_reasons"] = first(review, ["automated_review_reasons"])
            out["peakview_surrogate_manual_review_required"] = first(review, ["manual_review_required"])
            out["peakview_surrogate_eic_image"] = first(review, ["eic_image"])
            out["peakview_surrogate_interpretation"] = first(review, ["interpretation"])
            out["peakview_surrogate_action"] = action
            if "final_bucket" in out:
                out["final_bucket"] = new_bucket
            elif "latest_skill_bucket" in out:
                out["latest_skill_bucket"] = new_bucket
            out["limitations"] = "; ".join(
                value
                for value in [
                    out.get("limitations", ""),
                    "peakview_surrogate_not_vendor_confirmation",
                ]
                if value
            )
            decision_counts[decision] += 1
            adjusted_counts[action] += 1
        else:
            out["peakview_surrogate_review_status"] = "not_reviewed"
            out["peakview_surrogate_decision"] = ""
            out["peakview_surrogate_reasons"] = ""
            out["peakview_surrogate_manual_review_required"] = ""
            out["peakview_surrogate_eic_image"] = ""
            out["peakview_surrogate_interpretation"] = ""
            out["peakview_surrogate_action"] = "surrogate_missing_for_feature"
            adjusted_counts["surrogate_missing_for_feature"] += 1
        rows.append(out)

    write_csv(args.out, rows)
    summary = {
        "status": "ok",
        "candidates": len(candidates),
        "surrogate_rows": len(reviews),
        "matched_features": matched,
        "decision_counts": dict(decision_counts),
        "action_counts": dict(adjusted_counts),
        "output": str(args.out),
        "interpretation": "Automated surrogate review was merged conservatively; it can demote or document review need but cannot promote without vendor/manual/standard evidence.",
    }
    summary_path = args.summary or args.out.with_suffix(".summary.json")
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
