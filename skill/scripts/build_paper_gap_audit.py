#!/usr/bin/env python3
"""Build row-level paper-readiness gap audit for LC-MS/MS candidates."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = [
            "feature_id",
            "compound_name",
            "current_tier",
            "missing_standard",
            "missing_blank_qc",
            "missing_dad_pda",
            "missing_vendor_xic",
            "isomer_unresolved",
            "paper_gap_summary",
            "blank_qc_main_table_gate",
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


def index_support(rows: list[dict[str, str]]) -> tuple[set[str], set[str]]:
    feature_ids: set[str] = set()
    names: set[str] = set()
    for row in rows:
        fid = first(row, ["feature_id", "candidate_peak_id", "target_id"])
        name = first(row, ["compound", "compound_name", "name", "annotation", "refined_compound_name"])
        status = first(row, ["status", "evidence_status", "decision", "manual_decision"]).lower()
        if status and any(token in status for token in ["fail", "blocked", "missing", "reject"]):
            continue
        if fid:
            feature_ids.add(fid)
        if name:
            names.add(name.lower())
    return feature_ids, names


def support_match(row: dict[str, str], feature_ids: set[str], names: set[str]) -> bool:
    fid = first(row, ["feature_id", "candidate_peak_id", "target_id"])
    name = first(row, ["refined_compound_name", "initial_annotation", "annotation", "candidate_name", "compound"])
    return bool((fid and fid in feature_ids) or (name and name.lower() in names))


def blank_qc_available(summary: dict[str, Any]) -> bool:
    if not summary:
        return False
    if summary.get("blank_qc_gate") == "pass":
        return True
    blank_columns = summary.get("blank_columns") or []
    qc_columns = summary.get("qc_columns") or []
    return bool(blank_columns and qc_columns)


def vendor_xic_available(status_rows: list[dict[str, str]], manifest: dict[str, Any]) -> bool:
    for row in status_rows:
        if first(row, ["evidence_layer"]) == "PeakView_candidate_XIC_vendor_review" and first(row, ["status"]) == "complete":
            return True
    if manifest.get("status") == "complete_vendor_exports_present":
        return True
    if manifest.get("vendor_route_status") in {"complete_vendor_analyst_com_candidate_xic_export", "complete_vendor_no_gui_xic_export"}:
        return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Build paper gap audit for candidate rows.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--standards", type=Path)
    parser.add_argument("--dad-pda", type=Path)
    parser.add_argument("--blank-qc-summary", type=Path)
    parser.add_argument("--vendor-status", type=Path)
    parser.add_argument("--vendor-manifest", type=Path)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    standard_ids, standard_names = index_support(read_csv(args.standards))
    dad_ids, dad_names = index_support(read_csv(args.dad_pda))
    blank_qc_ok = blank_qc_available(read_json(args.blank_qc_summary))
    vendor_ok = vendor_xic_available(read_csv(args.vendor_status), read_json(args.vendor_manifest))

    rows: list[dict[str, Any]] = []
    for row in candidates:
        feature_id = first(row, ["feature_id", "candidate_peak_id", "target_id"])
        name = first(row, ["refined_compound_name", "initial_annotation", "annotation", "candidate_name", "compound"])
        tier = first(row, ["manuscript_tier", "tier", "table_bucket"])
        blockers = first(row, ["blockers", "gap", "reason"]).lower()
        identity_text = " ".join(
            first(
                row,
                [field],
            ).lower()
            for field in (
                "refined_compound_name",
                "original_annotation",
                "initial_annotation",
                "annotation",
                "candidate_name",
                "compound",
                "literature_target_name",
                "literature_call",
                "assigned_conservative_name",
                "assigned_name_level",
                "identity_blockers",
            )
        )
        text = " ".join([identity_text, tier.lower(), blockers])
        missing_standard = not support_match(row, standard_ids, standard_names)
        missing_dad = not support_match(row, dad_ids, dad_names)
        missing_blank_qc = not blank_qc_ok
        missing_vendor_xic = not vendor_ok
        isomer_unresolved = any(token in text for token in ["isomer", "unresolved", "position", "same_mz", "same m/z"])
        gaps = []
        if missing_standard:
            gaps.append("missing_standard")
        if missing_blank_qc:
            gaps.append("missing_blank_qc")
        if missing_dad:
            gaps.append("missing_dad_pda")
        if missing_vendor_xic:
            gaps.append("missing_vendor_xic")
        if isomer_unresolved:
            gaps.append("isomer_unresolved")
        rows.append(
            {
                "feature_id": feature_id,
                "compound_name": name,
                "current_tier": tier,
                "missing_standard": int(missing_standard),
                "missing_blank_qc": int(missing_blank_qc),
                "missing_dad_pda": int(missing_dad),
                "missing_vendor_xic": int(missing_vendor_xic),
                "isomer_unresolved": int(isomer_unresolved),
                "paper_gap_summary": ";".join(gaps) if gaps else "no_major_gap_recorded",
                "blank_qc_main_table_gate": "demote_main_to_supplementary" if missing_blank_qc else "pass",
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    audit_csv = args.out_dir / "paper_gap_audit.csv"
    write_csv(audit_csv, rows)
    summary = {
        "status": "complete_paper_gap_audit",
        "candidate_rows": len(candidates),
        "audit_rows": len(rows),
        "blank_qc_available": blank_qc_ok,
        "vendor_xic_available": vendor_ok,
        "outputs": {"paper_gap_audit": str(audit_csv)},
    }
    (args.out_dir / "paper_gap_audit_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
