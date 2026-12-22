#!/usr/bin/env python3
"""Split a gated LC-MS/MS master table into reportable final table categories."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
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


def is_do_not_report(row: dict[str, str]) -> bool:
    tier = first(row, ["manuscript_tier", "tier", "table_bucket"]).lower()
    human_call = first(row, ["human_like_call"]).lower()
    blockers = first(row, ["blockers", "paper_gap_summary", "same_peak_status", "peak_review_status", "human_like_limitations"]).lower()
    if "do_not_report" in tier or "do not report" in tier:
        return True
    if human_call.startswith("do_not_report"):
        return True
    fatal_tokens = [
        "failed",
        "fatal",
        "wrong_adduct",
        "no_ms2",
        "no_peak",
        "off_apex",
        "identity_conflict",
    ]
    return any(token in blockers for token in fatal_tokens)


def is_main(row: dict[str, str]) -> bool:
    tier = first(row, ["manuscript_tier", "tier", "table_bucket"]).lower()
    human_category = first(row, ["human_like_reporting_category"]).lower()
    human_call = first(row, ["human_like_call"]).lower()
    missing_blank_qc = first(row, ["missing_blank_qc"]) == "1"
    missing_vendor_xic = first(row, ["missing_vendor_xic"]) == "1"
    isomer_unresolved = first(row, ["isomer_unresolved"]) == "1"
    if human_category and human_category != "manuscript_main_tentative":
        return False
    if human_call and human_call not in {"credible_real_peak_tentative_annotation"}:
        return False
    return "main" in tier and not missing_blank_qc and not missing_vendor_xic and not isomer_unresolved and not is_do_not_report(row)


def category(row: dict[str, str]) -> str:
    human_category = first(row, ["human_like_reporting_category"]).lower()
    if human_category in {"manuscript_main_tentative", "supplementary_review", "do_not_report"}:
        if human_category == "do_not_report":
            return "do_not_report"
        if human_category == "supplementary_review":
            return "supplementary_review"
    if is_main(row):
        return "manuscript_main_tentative"
    if is_do_not_report(row):
        return "do_not_report"
    return "supplementary_review"


def curation_reason(row: dict[str, str]) -> str:
    if row.get("final_reporting_category") == "manuscript_main_tentative":
        return "main_table_retained"
    reasons: list[str] = []
    for key in ["missing_blank_qc", "missing_vendor_xic", "missing_standard", "missing_dad_pda", "isomer_unresolved"]:
        if first(row, [key]) == "1":
            reasons.append(key)
    for key in ["human_like_call", "human_like_limitations", "human_like_candidate_card"]:
        value = first(row, [key])
        if value:
            reasons.append(f"{key}:{value}")
    blockers = first(row, ["blockers", "same_peak_reason", "peak_review_status", "paper_gap_summary"])
    if blockers:
        reasons.append(blockers)
    return ";".join(dict.fromkeys(reasons)) if reasons else "not_main_after_final_evidence_gate"


def main() -> int:
    parser = argparse.ArgumentParser(description="Split final gated master table into manuscript-main, supplementary, and do-not-report CSVs.")
    parser.add_argument("--master", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    rows = read_csv(args.master)
    fields: list[str] = []
    for row in rows:
        row["final_reporting_category"] = category(row)
        row["curation_gap_reason"] = curation_reason(row)
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = ["final_reporting_category", "note"]

    main_rows = [row for row in rows if row.get("final_reporting_category") == "manuscript_main_tentative"]
    supplementary_rows = [row for row in rows if row.get("final_reporting_category") == "supplementary_review"]
    do_not_report_rows = [row for row in rows if row.get("final_reporting_category") == "do_not_report"]

    args.out_dir.mkdir(parents=True, exist_ok=True)
    main_csv = args.out_dir / "manuscript_main_tentative.csv"
    supplementary_csv = args.out_dir / "supplementary_review.csv"
    do_not_report_csv = args.out_dir / "do_not_report.csv"
    all_csv = args.out_dir / "all_rows_with_final_reporting_category.csv"
    curation_gap_csv = args.out_dir / "curation_gap_audit.csv"
    curation_gap_rows = [row for row in rows if row.get("final_reporting_category") != "manuscript_main_tentative"]

    write_csv(main_csv, main_rows, fields)
    write_csv(supplementary_csv, supplementary_rows, fields)
    write_csv(do_not_report_csv, do_not_report_rows, fields)
    write_csv(all_csv, rows, fields)
    write_csv(curation_gap_csv, curation_gap_rows, fields)

    summary = {
        "status": "complete_final_reporting_tables",
        "input_rows": len(rows),
        "manuscript_main_tentative": len(main_rows),
        "supplementary_review": len(supplementary_rows),
        "do_not_report": len(do_not_report_rows),
        "outputs": {
            "manuscript_main_tentative": str(main_csv),
            "supplementary_review": str(supplementary_csv),
            "do_not_report": str(do_not_report_csv),
            "all_rows": str(all_csv),
            "curation_gap_audit": str(curation_gap_csv),
        },
    }
    (args.out_dir / "final_reporting_tables_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
