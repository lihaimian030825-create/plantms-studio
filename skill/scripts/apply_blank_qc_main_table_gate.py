#!/usr/bin/env python3
"""Demote manuscript-main rows when blank/QC support is missing."""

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
            "feature_id",
            "manuscript_tier",
            "blank_qc_gate_action",
            "missing_standard",
            "missing_blank_qc",
            "missing_dad_pda",
            "missing_vendor_xic",
            "isomer_unresolved",
            "paper_gap_summary",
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply blank/QC hard gate to candidate table.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--paper-gap-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    gaps = read_csv(args.paper_gap_audit)
    gap_by_feature = {first(row, ["feature_id"]): row for row in gaps if first(row, ["feature_id"])}
    out: list[dict[str, Any]] = []
    demoted = 0
    missing_control_rows = 0
    for row in candidates:
        merged: dict[str, Any] = dict(row)
        fid = first(row, ["feature_id", "candidate_peak_id", "target_id"])
        gap = gap_by_feature.get(fid, {})
        tier = first(row, ["manuscript_tier", "tier", "table_bucket"])
        missing_blank_qc = first(gap, ["missing_blank_qc"]) == "1"
        if missing_blank_qc:
            missing_control_rows += 1
            merged["control_evidence_status"] = "blocked_missing_input"
            merged["qualitative_result_mode"] = "conservative_without_blank_qc"
            merged["control_claim_limit"] = "no_background_clean_or_qc_stability_claim"
        else:
            merged["control_evidence_status"] = "complete"
            merged["qualitative_result_mode"] = "controls_available"
            merged["control_claim_limit"] = ""
        if missing_blank_qc and "main" in tier.lower():
            merged["original_manuscript_tier"] = tier
            merged["manuscript_tier"] = "supplementary_review"
            merged["blank_qc_gate_action"] = "demoted_from_main_missing_blank_qc"
            demoted += 1
        else:
            merged["blank_qc_gate_action"] = "pass_or_not_main"
        for key in ["missing_standard", "missing_blank_qc", "missing_dad_pda", "missing_vendor_xic", "isomer_unresolved", "paper_gap_summary"]:
            if key in gap:
                merged[key] = gap[key]
        out.append(merged)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = args.out_dir / "final_master_blank_qc_gated.csv"
    write_csv(out_csv, out)
    summary = {
        "status": "complete_blank_qc_main_table_gate",
        "input_rows": len(candidates),
        "output_rows": len(out),
        "demoted_main_rows": demoted,
        "missing_blank_qc_rows": missing_control_rows,
        "blank_qc_evidence_status": "blocked_missing_input" if missing_control_rows else "complete",
        "analysis_continuation": "conservative_qualitative_analysis_allowed",
        "forbidden_claims_without_blank_qc": ["background_clean", "qc_stable", "cv_filtered"],
        "output": str(out_csv),
    }
    (args.out_dir / "blank_qc_main_table_gate_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
