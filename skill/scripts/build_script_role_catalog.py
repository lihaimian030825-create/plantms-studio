#!/usr/bin/env python
"""Build a role catalog for every script in this LC-MS/MS skill."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

MAIN_PIPELINE = {
    "run_lcmsms_analysis_agent.py",
    "preflight_analysis_toolchain.py",
    "build_feature_first_fresh_screening.py",
    "extract_openms_feature_table.py",
    "build_peak_first_candidate_universe.py",
    "build_ms2_acquisition_gap_list.py",
    "build_targeted_eic_rescue.py",
    "match_public_mgf_library.py",
    "search_candidate_literature.py",
    "build_substance_reference_evidence.py",
    "link_feature_table_to_mgf.py",
    "extract_eic_peak_images.py",
    "audit_feature_peak_evidence.py",
    "build_candidate_mgf_from_features.py",
    "audit_candidate_to_feature_same_peak.py",
    "group_isotopes_adducts.py",
    "refine_strict_same_peak_candidates.py",
    "build_paper_gap_audit.py",
    "apply_blank_qc_main_table_gate.py",
    "build_human_like_candidate_review.py",
    "build_standard_priority_list.py",
    "split_final_reporting_tables.py",
    "build_review_priority_queue.py",
    "render_final_paper_table_image.py",
    "generate_manuscript_text.py",
    "audit_method_execution_completeness.py",
    "build_workflow_gate_manifest.py",
    "run_peakview_escalation_controller.py",
    "run_tool_retry_controller.py",
    "target_backsearch_raw_features.py",
    "score_target_coverage.py",
    "check_rt_alignment.py",
}


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def infer_module(name: str) -> str:
    stem = name.removesuffix(".py")
    if name == "run_final_lcmsms_pipeline.py":
        return "orchestrator"
    if name == "build_review_priority_queue.py":
        return "reporting"
    if name in {"run_lcmsms_analysis_agent.py", "preflight_analysis_toolchain.py", "run_tool_retry_controller.py"}:
        return "intake_conversion"
    if "ms1_ms2_linkage" in stem:
        return "feature_extraction"
    if "sirius" in stem or "metfrag" in stem or "library" in stem or "pubchem" in stem or "gnps" in stem or "identity" in stem:
        return "identity_annotation"
    if "mzmine" in stem or "msdial" in stem or "openms" in stem or "feature" in stem:
        return "feature_extraction"
    if "peakview" in stem or "vendor" in stem or "dad" in stem or "eic" in stem or "sic" in stem or "peak" in stem:
        return "peak_evidence"
    if "manual" in stem or "reference" in stem or "target" in stem or "missing" in stem or "beyond" in stem:
        return "target_backsearch"
    if "report" in stem or "render" in stem or "manuscript" in stem or "summarize" in stem or "count_ladder" in stem:
        return "reporting"
    if "route" in stem or "entry_gate" in stem or "proteowizard" in stem or "raw" in stem:
        return "intake_conversion"
    if stem.startswith(("audit_skill", "diagnose_tool")):
        return "quality_audit"
    return "optional_helpers"


def infer_trigger(module: str, name: str) -> str:
    if name == "run_final_lcmsms_pipeline.py":
        return "every full rerun, disputed result, manual comparison, or manuscript-count answer"
    if name in MAIN_PIPELINE:
        return "active full pipeline route"
    if name == "run_analyst_com_dad_export.py":
        return "SCIEX WIFF selected-wavelength DAD/PDA route is active"
    return {
        "identity_annotation": "current library, SIRIUS, PubChem, GNPS, MetFrag, or identity-target evidence exists",
        "feature_extraction": "primary feature table or feature cross-check route is required",
        "peak_evidence": "paper-grade, disputed, PeakView, vendor, or EIC evidence route is active",
        "target_backsearch": "manual, screenshot, literature, or plant-target table exists",
        "reporting": "final report, manuscript draft, or delivery artifact is requested",
        "intake_conversion": "new raw dataset, route inference, or conversion audit is active",
        "quality_audit": "skill release, workflow criticism, or toolchain audit is active",
    }.get(module, "specific route documents call this helper")


def infer_role(module: str, name: str) -> str:
    if name == "run_final_lcmsms_pipeline.py":
        return "canonical final orchestrator"
    if name == "run_analyst_com_dad_export.py":
        return "background SCIEX selected-wavelength chromatogram extraction"
    return {
        "identity_annotation": "candidate identity support or conservative naming route",
        "feature_extraction": "feature table creation, conversion, linkage, or cross-validation",
        "peak_evidence": "peak reality, EIC, vendor review, coelution, or isomer evidence",
        "target_backsearch": "target recovery, manual comparison, or false-negative audit",
        "reporting": "reporting, count ladder, figure, or manuscript text production",
        "intake_conversion": "sample routing, entry gate, raw conversion, or preflight",
        "quality_audit": "skill or method quality audit",
    }.get(module, name.removesuffix(".py").replace("_", " "))


def infer_decision_weight(name: str, module: str) -> str:
    if name == "run_final_lcmsms_pipeline.py":
        return "decisive_for_all_full_runs"
    if name in MAIN_PIPELINE:
        return "decisive_for_active_route"
    if module in {"identity_annotation", "feature_extraction", "peak_evidence", "target_backsearch", "intake_conversion"}:
        return f"conditional_decisive_for_{module}"
    if module == "quality_audit":
        return "decisive_for_skill_release_not_for_each_sample"
    return "supporting_or_legacy_review"


def infer_keep_decision(decision_weight: str, name: str) -> str:
    if name == "run_final_lcmsms_pipeline.py" or decision_weight == "decisive_for_active_route":
        return "keep_main"
    if decision_weight.startswith("conditional_decisive"):
        return "merge_candidate"
    if decision_weight.startswith("decisive_for_skill"):
        return "keep_maintenance"
    return "review_for_merge_or_archive"


def infer_input(module: str, name: str) -> str:
    if name == "run_analyst_com_dad_export.py":
        return "SCIEX WIFF, selected wavelengths, registered 32-bit Analyst COM runtime"
    return {
        "orchestrator": "agent state, entry-gate manifest, raw file, mzML/MGF or accepted current artifacts",
        "identity_annotation": "candidate table plus optional target, library, SIRIUS, PubChem, GNPS, or MetFrag evidence",
        "feature_extraction": "mzML, MGF, feature table, or external feature export",
        "peak_evidence": "candidate table plus mzML, vendor export, screenshot, or manual review",
        "target_backsearch": "target table plus raw feature universe",
        "reporting": "gated master table and final evidence artifacts",
        "intake_conversion": "raw files, metadata, tools directory, or conversion outputs",
        "quality_audit": "skill directory or analysis directory",
    }.get(module, "route-specific input")


def infer_output(module: str, name: str) -> str:
    if name == "run_analyst_com_dad_export.py":
        return "dad_chromatogram.csv, dad_auto_export_manifest.json, dad_auto_export_status.csv"
    return {
        "orchestrator": "final_pipeline_manifest.json, final_count_ladder.csv, final_master_evidence_table.csv",
        "identity_annotation": "identity evidence CSV/JSON or conservative putative identity table",
        "feature_extraction": "feature table, feature-MS2 link audit, or blocked route state",
        "peak_evidence": "row-level peak evidence, EIC audit, vendor review, or blocked route state",
        "target_backsearch": "target_backsearch_audit.csv, target coverage summary, or false-negative audit",
        "reporting": "report CSV/PNG/Markdown",
        "intake_conversion": "agent state, route manifest, conversion audit, or preflight ledger",
        "quality_audit": "audit CSV/JSON",
    }.get(module, "route-specific artifact")


def build_catalog(skill_dir: Path) -> list[dict[str, str]]:
    scripts_dir = skill_dir / "scripts"
    final_text = read_text(scripts_dir / "run_final_lcmsms_pipeline.py")
    doc_text = "\n".join(read_text(path) for path in [skill_dir / "SKILL.md", *sorted((skill_dir / "references").glob("*.md"))])
    rows: list[dict[str, str]] = []
    for path in sorted(scripts_dir.glob("*.py")):
        name = path.name
        module = infer_module(name)
        decision_weight = infer_decision_weight(name, module)
        rows.append(
            {
                "script": name,
                "module": module,
                "role": infer_role(module, name),
                "trigger_condition": infer_trigger(module, name),
                "required_input": infer_input(module, name),
                "primary_output": infer_output(module, name),
                "decision_weight": decision_weight,
                "keep_decision": infer_keep_decision(decision_weight, name),
                "consolidation_target": "none" if module == "orchestrator" else module,
                "run_in_every_dataset": "yes" if decision_weight in {"decisive_for_all_full_runs", "decisive_for_active_route"} else "no",
                "used_by_final_orchestrator": "yes" if name in final_text and name != "run_final_lcmsms_pipeline.py" else "no",
                "referenced_by_docs": "yes" if name in doc_text else "no",
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows: list[dict[str, str]]) -> dict[str, object]:
    counts: dict[str, int] = {}
    keep_counts: dict[str, int] = {}
    for row in rows:
        counts[row["decision_weight"]] = counts.get(row["decision_weight"], 0) + 1
        keep_counts[row["keep_decision"]] = keep_counts.get(row["keep_decision"], 0) + 1
    return {
        "script_count": len(rows),
        "decision_weight_counts": counts,
        "keep_decision_counts": keep_counts,
        "evidence_scope": "static_wiring_only_not_runtime_or_accuracy_value",
        "hard_statement": "Not every script is decisive for every run. This catalog proves static role and wiring only; use build_script_value_audit.py for runtime, artifact, downstream-consumer, and benchmark evidence.",
    }


def write_markdown(path: Path, rows: list[dict[str, str]], summary: dict[str, object]) -> None:
    conditional = sum(v for k, v in summary["decision_weight_counts"].items() if str(k).startswith("conditional_decisive"))
    lines = [
        "# Script Role Catalog",
        "",
        "This file is generated from the current skill scripts.",
        "",
        f"- script_count: {summary['script_count']}",
        f"- decisive_for_all_full_runs: {summary['decision_weight_counts'].get('decisive_for_all_full_runs', 0)}",
        f"- decisive_for_active_route: {summary['decision_weight_counts'].get('decisive_for_active_route', 0)}",
        f"- conditional_decisive: {conditional}",
        "",
        "| Script | Module | Decision weight | Keep decision | Trigger |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(f"| `{row['script']}` | {row['module']} | {row['decision_weight']} | {row['keep_decision']} | {row['trigger_condition']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-dir", type=Path, default=ROOT)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    rows = build_catalog(args.skill_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(rows)
    write_csv(args.out_dir / "script_role_catalog.csv", rows)
    write_markdown(args.out_dir / "script_role_catalog.md", rows, summary)
    (args.out_dir / "script_role_catalog_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
