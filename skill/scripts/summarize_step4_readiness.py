#!/usr/bin/env python
"""Summarize Step 4 feature-processing readiness from all audits."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def count(summary: dict[str, Any], section: str, key: str) -> int:
    obj = summary.get(section)
    if not isinstance(obj, dict):
        return 0
    try:
        return int(obj.get(key, 0))
    except Exception:
        return 0


def plan_decision(plan: dict[str, Any]) -> dict[str, Any]:
    decision = plan.get("decision") if isinstance(plan.get("decision"), dict) else {}
    return decision


def build_status(args: argparse.Namespace) -> dict[str, Any]:
    plan = read_json(args.feature_processing_plan)
    parameter_selection = read_json(args.parameter_selection)
    link = read_json(args.ms2_link_summary)
    peak = read_json(args.peak_evidence_summary)
    qc = read_json(args.feature_qc_summary)

    decision = plan_decision(plan)
    selected_route = decision.get("selected_route", "")
    route_status = decision.get("route_status", "")
    blocked_claims = set(decision.get("blocked_claims", []) or [])
    warnings = set(decision.get("warnings", []) or [])
    required_next = list(decision.get("required_next", []) or [])

    parameter_status = parameter_selection.get("status", "")
    if parameter_selection and parameter_status != "selected":
        blocked_claims.add("feature_extraction_parameter_selection")
        warnings.add(parameter_status)
        required_next.append("Select or validate a feature-extraction parameter profile before final feature extraction.")

    link_status_counts = link.get("status_counts", {}) if isinstance(link.get("status_counts"), dict) else {}
    linked = int(link_status_counts.get("linked_ms2", 0) or 0)
    no_link = sum(int(link_status_counts.get(key, 0) or 0) for key in ("no_ms2_link", "ambiguous_ms2_link", "weak_ms2_link"))
    if link and linked > 0 and no_link > 0:
        warnings.add("feature_ms2_link_partial")
        required_next.append("Use linked MS2 rows for annotation; keep unlinked/ambiguous rows as review or unknown features.")
    elif link and no_link > 0:
        blocked_claims.add("feature_ms2_link_incomplete")
        warnings.add("feature_ms2_link_incomplete")
        required_next.append("Fix feature-to-MS2 linkage or demote unlinked/ambiguous rows before exact naming.")
    if not link and selected_route not in {"mgf_fallback", "blocked_no_usable_processing_input"}:
        blocked_claims.add("feature_ms2_link_audit_missing")
        required_next.append("Run link_feature_table_to_mgf.py after a feature table is selected.")

    peak_counts = peak.get("status_counts", {}) if isinstance(peak.get("status_counts"), dict) else {}
    peak_pass = int(peak_counts.get("peak_evidence_pass", 0) or 0)
    peak_review = sum(int(peak_counts.get(key, 0) or 0) for key in ("usable_but_needs_manual_review", "review_or_demote"))
    if peak and peak_review > 0:
        warnings.add("peak_evidence_review_needed")
        required_next.append("Review or demote rows with missing peak width, off-apex MS2, poor shape, coelution, or blank signal.")
    if not peak and selected_route not in {"mgf_fallback", "blocked_no_usable_processing_input"}:
        blocked_claims.add("feature_peak_evidence_audit_missing")
        required_next.append("Run audit_feature_peak_evidence.py before manuscript-main promotion.")

    qc_counts = qc.get("status_counts", {}) if isinstance(qc.get("status_counts"), dict) else {}
    qc_problem = sum(int(qc_counts.get(key, 0) or 0) for key in ("review_or_filter", "usable_but_incomplete_qc"))
    if qc and qc_problem > 0:
        warnings.add("feature_table_qc_incomplete_or_failed")
        blocked_claims.add("background_qc_claims_blocked")
    if not qc:
        blocked_claims.add("feature_table_without_qc_audit")
        warnings.add("feature_qc_summary_missing")

    if route_status == "blocked":
        overall = "blocked"
    elif route_status in {"feature_extraction_required", "feature_extraction_configured", "feature_table_conversion_required"}:
        overall = "feature_extraction_not_complete"
    elif selected_route == "mgf_fallback":
        overall = "screening_only"
    elif blocked_claims.intersection({"feature_ms2_link_incomplete", "feature_ms2_link_audit_missing", "feature_peak_evidence_audit_missing"}):
        overall = "review_before_annotation"
    elif linked > 0 and peak_pass > 0:
        overall = "step4_ready_for_row_level_annotation"
    elif "feature_table_without_qc_audit" in blocked_claims or "background_qc_claims_blocked" in blocked_claims:
        overall = "annotation_allowed_main_table_limited"
    else:
        overall = "step4_ready_for_annotation"

    manuscript_main_allowed = overall in {"step4_ready_for_annotation", "step4_ready_for_row_level_annotation"}
    annotation_allowed = overall in {
        "step4_ready_for_annotation",
        "step4_ready_for_row_level_annotation",
        "annotation_allowed_main_table_limited",
        "screening_only",
    }
    return {
        "overall_step4_status": overall,
        "annotation_allowed": annotation_allowed,
        "manuscript_main_allowed": manuscript_main_allowed,
        "selected_route": selected_route,
        "route_status": route_status,
        "linked_ms2_features": linked,
        "problem_ms2_links": no_link,
        "peak_evidence_pass": peak_pass,
        "peak_evidence_review_needed": peak_review,
        "warnings": sorted(warnings),
        "blocked_claims": sorted(blocked_claims),
        "required_next": list(dict.fromkeys(required_next)),
        "inputs": {
            "feature_processing_plan": str(args.feature_processing_plan) if args.feature_processing_plan else "",
            "parameter_selection": str(args.parameter_selection) if args.parameter_selection else "",
            "ms2_link_summary": str(args.ms2_link_summary) if args.ms2_link_summary else "",
            "peak_evidence_summary": str(args.peak_evidence_summary) if args.peak_evidence_summary else "",
            "feature_qc_summary": str(args.feature_qc_summary) if args.feature_qc_summary else "",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize Step 4 feature-processing readiness.")
    parser.add_argument("--feature-processing-plan", type=Path)
    parser.add_argument("--parameter-selection", type=Path)
    parser.add_argument("--ms2-link-summary", type=Path)
    parser.add_argument("--peak-evidence-summary", type=Path)
    parser.add_argument("--feature-qc-summary", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    report = build_status(args)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "step4_readiness_summary.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    with (args.out_dir / "step4_readiness_summary.md").open("w", encoding="utf-8") as handle:
        handle.write("# Step 4 Readiness Summary\n\n")
        for key in (
            "overall_step4_status",
            "annotation_allowed",
            "manuscript_main_allowed",
            "selected_route",
            "route_status",
            "linked_ms2_features",
            "problem_ms2_links",
            "peak_evidence_pass",
            "peak_evidence_review_needed",
        ):
            handle.write(f"- {key}: {report[key]}\n")
        handle.write("\n## Required Next\n\n")
        for item in report["required_next"]:
            handle.write(f"- {item}\n")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
