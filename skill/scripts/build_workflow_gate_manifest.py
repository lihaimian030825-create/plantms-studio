#!/usr/bin/env python
"""Build an auditable gate manifest for a plant LC-MS/MS analysis run."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


MANUAL_TARGET_FILENAME_TOKENS = {
    "manual",
    "senior",
    "screenshot",
    "supervisor",
    "user_target",
    "visible_target",
    "reference_identification",
}
MANUAL_TARGET_EXCLUDE_TOKENS = {
    "audit",
    "backsearch",
    "beyond_manual",
    "candidate_evidence",
    "comparison",
    "coverage",
    "curation",
    "false_negative",
    "final",
    "high_recall",
    "merged",
    "score",
    "summary",
}
TARGET_NAME_COLUMNS = {
    "compound",
    "paper_compound",
    "reference_name",
    "compound_or_family",
    "annotation",
    "name",
}
TARGET_MZ_COLUMNS = {
    "target_mz",
    "target_precursor_mz",
    "precursor_mz",
    "expected_mz",
    "reference_observed_mz",
}


GATES = [
    {
        "step": "step1_intake",
        "purpose": "Identify sample, polarity, raw completeness, and support materials.",
        "required": ["**/strict_entry_gate_manifest.json", "**/analysis_route.json"],
        "optional": ["**/qual_metadata.csv", "**/blocked_route_missing_metadata.json", "**/blocked_raw_pair_missing.json"],
    },
    {
        "step": "step2_route",
        "purpose": "Use plant/part/flower-state/polarity as the binding controller.",
        "required": ["**/analysis_route.json"],
        "optional": ["**/selected_plant_literature_targets.csv"],
    },
    {
        "step": "step3_raw_qa_conversion",
        "purpose": "Confirm raw readability and mzML/MGF integrity.",
        "required": ["**/dual_conversion_audit.json"],
        "optional": ["**/conversion_manifest.json", "**/*tic*bpc*.csv", "**/run_summary*"],
    },
    {
        "step": "step4_feature_and_peak_evidence",
        "purpose": "Create or audit feature table, MS1-MS2 links, and EIC/peak evidence.",
        "required": ["**/primary_feature_processing_plan.json", "**/tool_integration_gap_report.csv"],
        "optional": [
            "**/feature_mgf_ms2_link_summary.json",
            "**/eic_peak_image_audit.csv",
            "**/feature_peak_evidence_summary.json",
            "**/feature_cross_validation_matrix.csv",
            "**/feature_cross_validation_summary.json",
        ],
    },
    {
        "step": "step5_candidate_universe",
        "purpose": "Build open-discovery candidates and target back-search candidates.",
        "required": ["**/*candidate*.csv"],
        "optional": ["**/target_backsearch_audit.csv", "**/public_library_feature_matches.csv", "**/ms2_network_nodes.csv"],
    },
    {
        "step": "step6_evidence_matrix",
        "purpose": "Merge standards, PeakView/EIC, library, SIRIUS, PubChem, literature, and network evidence.",
        "required": ["**/*evidence*.csv"],
        "optional": ["**/*sirius*summary*.csv", "**/*pubchem*.csv", "**/peakview_manual_review*.csv"],
    },
    {
        "step": "step7_final_gates_and_outputs",
        "purpose": "Produce count ladder, curation gap audit, final main/review tables, and limitations.",
        "required": [
            "**/*count*ladder*.csv",
            "**/*curation*gap*.csv",
            "**/paper_gap_audit.csv",
            "**/final_master_blank_qc_gated.csv",
            "**/standard_priority_list.csv",
            "**/candidate_feature_spectra.mgf",
            "**/*manuscript_main*.csv",
            "**/*supplementary*.csv",
            "**/*review*.csv",
            "**/do_not_report.csv",
            "**/final_reporting_table.png",
            "**/manuscript_methods_results_draft.md",
        ],
        "optional": ["**/*count*ladder*.csv", "**/*curation*gap*.csv", "**/*main*.csv", "**/*review*.csv", "**/*Table*.png"],
    },
]


def find_matches(root: Path, patterns: list[str]) -> list[str]:
    matches: list[str] = []
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.is_file():
                matches.append(str(path))
    return sorted(set(matches))


def artifact_is_readable(path: Path) -> tuple[bool, str]:
    if not path.exists() or not path.is_file():
        return False, "missing"
    if path.stat().st_size <= 0:
        return False, "empty_file"
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = read_json(path)
        if not data:
            return False, "json_empty_or_unreadable"
    elif suffix == ".csv":
        try:
            with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                reader = csv.reader(handle)
                header = next(reader, None)
            if not header:
                return False, "csv_header_missing"
        except Exception:
            return False, "csv_unreadable"
    return True, "readable"


def find_valid_matches(root: Path, patterns: list[str]) -> tuple[list[str], list[str]]:
    valid: list[str] = []
    invalid: list[str] = []
    for match in find_matches(root, patterns):
        path = Path(match)
        ok, reason = artifact_is_readable(path)
        if ok:
            valid.append(match)
        else:
            invalid.append(f"{match}::{reason}")
    return sorted(set(valid)), sorted(set(invalid))


def read_json(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_csv_rows(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            return list(csv.DictReader(handle))
    except Exception:
        return []


def csv_header(path: Path) -> list[str]:
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            reader = csv.reader(handle)
            return [str(item).strip() for item in next(reader, [])]
    except Exception:
        return []


def looks_like_manual_target_csv(path: Path) -> bool:
    name = path.name.lower()
    if path.suffix.lower() != ".csv":
        return False
    if not any(token in name for token in MANUAL_TARGET_FILENAME_TOKENS):
        return False
    if any(token in name for token in MANUAL_TARGET_EXCLUDE_TOKENS):
        return False
    headers = {item.lower().strip() for item in csv_header(path)}
    return bool(headers & TARGET_NAME_COLUMNS) and bool(headers & TARGET_MZ_COLUMNS)


def discover_manual_target_inputs(analysis_dir: Path, out_dir: Path) -> list[Path]:
    if not analysis_dir.exists():
        return []
    out_resolved = out_dir.resolve() if out_dir.exists() else out_dir
    candidates: list[Path] = []
    for path in analysis_dir.rglob("*.csv"):
        try:
            resolved = path.resolve()
        except Exception:
            resolved = path
        try:
            if out_resolved in resolved.parents:
                continue
        except Exception:
            pass
        if looks_like_manual_target_csv(path) and read_csv_rows(path):
            candidates.append(path)
    return sorted(set(candidates), key=lambda item: str(item).lower())


def first_match(root: Path, patterns: list[str]) -> Path | None:
    matches = find_matches(root, patterns)
    return Path(matches[0]) if matches else None


def peakview_candidate_xic_complete(analysis_dir: Path) -> tuple[bool, list[str], str]:
    """Return whether PeakView row-level XIC/manual review evidence is complete."""
    row_level_artifacts = find_matches(
        analysis_dir,
        [
            "**/peakview_manual_review*.csv",
            "**/exports/*xic*.txt",
            "**/exports/*xic*.csv",
            "**/screenshots/*xic*.png",
            "**/screenshots/*peakview*.png",
        ],
    )
    status_files = find_matches(analysis_dir, ["**/peakview_current_status.csv", "**/*peakview*status*.csv"])
    explicit_blocked_status: list[str] = []
    for status_file in status_files:
        for row in read_csv_rows(Path(status_file)):
            layer = row.get("evidence_layer", "")
            status = row.get("status", "")
            if layer == "PeakView_candidate_XIC_vendor_review" and status == "complete":
                return True, sorted(set(row_level_artifacts + [status_file])), "peakview_candidate_xic_status_complete"
            if layer == "PeakView_candidate_XIC_vendor_review" and status.startswith("blocked"):
                explicit_blocked_status.append(status_file)

    manifest_files = find_matches(analysis_dir, ["**/peakview_vendor_export_manifest.json"])
    xic_manifest_count = 0
    for manifest_file in manifest_files:
        manifest = read_json(Path(manifest_file))
        for export in manifest.get("exports", []) or []:
            export_type = str(export.get("export_type", "")).lower()
            export_file = str(export.get("export_file", ""))
            if "xic" in export_type or "xic" in export_file.lower():
                xic_manifest_count += 1
    if not explicit_blocked_status and row_level_artifacts and xic_manifest_count:
        return True, sorted(set(row_level_artifacts + manifest_files)), "peakview_xic_export_artifacts_present"

    fast_route_files = find_matches(analysis_dir, ["**/peakview_fast_route_manifest.json"])
    for fast_route_file in fast_route_files:
        manifest = read_json(Path(fast_route_file))
        vendor_status = str(manifest.get("vendor_route_status", ""))
        selected_route = str(manifest.get("selected_landed_route", ""))
        if vendor_status in {
            "complete_vendor_analyst_com_candidate_xic_export",
            "complete_vendor_no_gui_xic_export",
        } or selected_route in {
            "analyst_com_candidate_xic_export",
            "vendor_no_gui_xic_export",
        }:
            return True, sorted(set(row_level_artifacts + manifest_files + fast_route_files)), "peakview_fast_route_candidate_xic_complete"

    analyst_probe_files = find_matches(analysis_dir, ["**/analyst_com_vendor_probe.json"])
    for probe_file in analyst_probe_files:
        probe = read_json(Path(probe_file))
        if probe.get("status") == "complete_candidate_xic_export":
            return True, sorted(set(row_level_artifacts + manifest_files + fast_route_files + analyst_probe_files)), "analyst_com_candidate_xic_complete"

    if manifest_files:
        return False, sorted(set(row_level_artifacts + manifest_files + fast_route_files + analyst_probe_files + status_files)), "peakview_manifest_exists_but_candidate_xic_missing"
    if explicit_blocked_status:
        return False, sorted(set(row_level_artifacts + fast_route_files + analyst_probe_files + status_files)), "peakview_current_status_blocks_candidate_xic"
    return False, sorted(set(row_level_artifacts + fast_route_files + analyst_probe_files + status_files)), "peakview_candidate_xic_artifact_missing"


def final_table_artifacts_complete(analysis_dir: Path) -> tuple[bool, list[str], str]:
    """Require explicit main, review/supplementary, and do-not-report tables."""
    main_patterns = [
        "**/*manuscript_main*.csv",
        "**/*_main.csv",
        "**/*main_table*.csv",
        "**/*main*.csv",
    ]
    review_patterns = [
        "**/*supplementary*.csv",
        "**/*supp*.csv",
        "**/*review*.csv",
        "**/*high_priority*.csv",
    ]
    do_not_report_patterns = [
        "**/*do_not_report*.csv",
        "**/*do-not-report*.csv",
        "**/*not_report*.csv",
    ]
    main_artifacts, main_invalid = find_valid_matches(analysis_dir, main_patterns)
    review_artifacts, review_invalid = find_valid_matches(analysis_dir, review_patterns)
    do_not_report_artifacts, do_not_report_invalid = find_valid_matches(analysis_dir, do_not_report_patterns)
    artifacts = sorted(set(main_artifacts + review_artifacts + do_not_report_artifacts))
    missing = []
    if not main_artifacts:
        missing.append("main_table_missing")
    if not review_artifacts:
        missing.append("review_or_supplementary_table_missing")
    if not do_not_report_artifacts:
        missing.append("do_not_report_table_missing")
    invalid = sorted(set(main_invalid + review_invalid + do_not_report_invalid))
    note_parts = []
    if missing:
        note_parts.append(";".join(missing))
    if invalid:
        note_parts.append("invalid=" + ";".join(invalid[:6]))
    return not missing, artifacts, "complete_final_table_categories" if not missing else "|".join(note_parts)


STRICT_FINAL_REQUIREMENTS = [
    {
        "step": "strict_entry_gate",
        "purpose": "Raw analysis must not start until route fields and raw pairing pass.",
        "patterns": ["**/strict_entry_gate_manifest.json"],
        "blocked_status": "blocked_strict_entry_gate_missing",
    },
    {
        "step": "strict_route",
        "purpose": "Route must identify plant/sample, part, flower state, polarity, and continue_allowed state.",
        "patterns": ["**/analysis_route.json"],
        "blocked_status": "blocked_route_missing",
    },
    {
        "step": "strict_raw_qa",
        "purpose": "Raw conversion/readability audit must exist before candidate naming or final counts.",
        "patterns": ["**/dual_conversion_audit.json"],
        "blocked_status": "blocked_raw_qa_missing",
    },
    {
        "step": "strict_high_recall_targets",
        "purpose": "High-recall target set must exist for unfamiliar, plant-specific, disputed, or rerun datasets.",
        "patterns": ["**/high_recall_targets.csv", "**/feature_first_fresh_initial_screening_candidates.csv"],
        "blocked_status": "blocked_high_recall_targets_missing",
    },
    {
        "step": "strict_independent_candidate_universe",
        "purpose": "Independent raw/open-discovery candidate universe must exist before manual/reference comparison.",
        "patterns": [
            "**/independent_candidate_universe.csv",
            "**/mgf_all_features.csv",
            "**/mgf_rule_matches_scored.csv",
            "**/step4_msdial_row_level_features.csv",
            "**/step6_candidate_evidence_matrix.csv",
            "**/feature_first_fresh_initial_screening_candidates.csv",
        ],
        "blocked_status": "blocked_independent_candidate_universe_missing",
    },
    {
        "step": "strict_feature_processing_plan",
        "purpose": "Feature-processing route and tool-gap state must be explicit.",
        "patterns": [
            "**/primary_feature_processing_plan.json",
            "**/tool_integration_gap_report.csv",
            "**/feature_mgf_ms2_link_summary.json",
            "**/eic_peak_image_summary.json",
        ],
        "blocked_status": "blocked_feature_processing_plan_or_tool_gap_missing",
    },
    {
        "step": "strict_ms1_ms2_linkage",
        "purpose": "MS2 spectra must be linked to features by m/z and RT for peak-level claims.",
        "patterns": ["**/feature_mgf_ms2_link_audit.csv", "**/feature_mgf_ms2_link_summary.json"],
        "blocked_status": "blocked_ms1_ms2_linkage_missing",
    },
    {
        "step": "strict_candidate_to_feature_same_peak",
        "purpose": "Candidate rows must be back-linked to feature-MS2 evidence by precursor m/z and RT before row-level promotion.",
        "patterns": [
            "**/candidate_to_feature_ms1_ms2_same_peak_audit.csv",
            "**/candidate_to_feature_ms1_ms2_same_peak_summary.json",
        ],
        "blocked_status": "blocked_candidate_to_feature_same_peak_audit_missing",
    },
    {
        "step": "strict_candidate_mgf_from_features",
        "purpose": "Candidate feature spectra MGF must exist when raw feature universe support is present.",
        "patterns": ["**/candidate_feature_spectra.mgf", "**/candidate_feature_spectra_summary.json"],
        "blocked_status": "blocked_candidate_mgf_from_features_missing",
    },
    {
        "step": "strict_peak_review",
        "purpose": "EIC/PeakView/surrogate peak-reality artifact must exist before manuscript-main or disputed peak claims.",
        "patterns": [
            "**/eic_peak_image_audit.csv",
            "**/feature_peak_evidence_audit.csv",
            "**/automated_peakview_surrogate_review.csv",
            "**/peakview_manual_review*.csv",
            "**/peakview_vendor_export_manifest.json",
        ],
        "blocked_status": "blocked_peak_review_missing",
    },
    {
        "step": "strict_evidence_matrix",
        "purpose": "Candidate evidence matrix must be built from the high-recall/open-discovery union.",
        "patterns": [
            "**/step6_candidate_evidence_matrix.csv",
            "**/*candidate_evidence_matrix*.csv",
            "**/*feature_evidence_matrix*.csv",
            "**/*evidence_matrix*.csv",
            "**/final_master_evidence_table.csv",
            "**/human_like_reviewed_master.csv",
        ],
        "blocked_status": "blocked_evidence_matrix_missing",
    },
    {
        "step": "strict_precursor_adduct_audit",
        "purpose": "Precursor/adduct/polarity consistency must be audited before promotion.",
        "patterns": ["**/precursor_adduct_audit.csv"],
        "blocked_status": "blocked_precursor_adduct_audit_missing",
    },
    {
        "step": "strict_ms1_ms2_identity_audit",
        "purpose": "MS1/MS2 identity consistency must be audited for diagnostic classes.",
        "patterns": ["**/ms1_ms2_identity_consistency_audit.csv"],
        "blocked_status": "blocked_ms1_ms2_identity_audit_missing",
    },
    {
        "step": "strict_plant_tissue_plausibility",
        "purpose": "Plant/tissue plausibility gate must run for plant samples before final naming.",
        "patterns": ["**/plant_tissue_plausibility_gate.csv", "**/plant_tissue_plausibility_summary.json"],
        "blocked_status": "blocked_plant_tissue_plausibility_missing",
    },
    {
        "step": "strict_peak_coelution_isomer",
        "purpose": "Peak/coelution/isomer gate must run before exact-name promotion and deduplication.",
        "patterns": ["**/peak_coelution_isomer_gate.csv", "**/peak_coelution_isomer_summary.json"],
        "blocked_status": "blocked_peak_coelution_isomer_missing",
    },
    {
        "step": "strict_count_ladder",
        "purpose": "Candidate count ladder must exist before answering any count question.",
        "patterns": ["**/*count*ladder*.csv", "**/candidate_count_ladder.csv", "**/*count*ladder*.json"],
        "blocked_status": "blocked_count_ladder_missing",
    },
    {
        "step": "strict_paper_gap_audit",
        "purpose": "Every manuscript-facing row must carry missing standard, blank/QC, DAD/PDA, vendor XIC, and isomer gap fields.",
        "patterns": ["**/paper_gap_audit.csv"],
        "blocked_status": "blocked_paper_gap_audit_missing",
    },
    {
        "step": "strict_blank_qc_main_table_gate",
        "purpose": "Main-table rows without blank/QC support must be demoted before final reporting.",
        "patterns": ["**/final_master_blank_qc_gated.csv", "**/blank_qc_main_table_gate_summary.json"],
        "blocked_status": "blocked_blank_qc_main_table_gate_missing",
    },
    {
        "step": "strict_standard_priority_list",
        "purpose": "Authentic-standard follow-up priorities must be ranked from paper-gap uncertainty.",
        "patterns": ["**/standard_priority_list.csv"],
        "blocked_status": "blocked_standard_priority_list_missing",
    },
    {
        "step": "strict_curation_gap",
        "purpose": "Curation-gap audit must explain credible candidates left out of formatted tables.",
        "patterns": ["**/*curation*gap*.csv"],
        "blocked_status": "blocked_curation_gap_missing",
    },
    {
        "step": "strict_final_tables",
        "purpose": "Main/review/do-not-report outputs must exist before final manuscript-style reporting.",
        "patterns": ["**/*manuscript_main*.csv", "**/*supplementary*.csv", "**/*review*.csv", "**/*do_not_report*.csv"],
        "blocked_status": "blocked_final_tables_missing",
    },
    {
        "step": "strict_final_table_image",
        "purpose": "Final image table must exist for image-format reporting.",
        "patterns": ["**/final_reporting_table.png"],
        "blocked_status": "blocked_final_table_image_missing",
    },
    {
        "step": "strict_manuscript_text_draft",
        "purpose": "Manuscript draft text must exist for report-writing output.",
        "patterns": ["**/manuscript_methods_results_draft.md"],
        "blocked_status": "blocked_manuscript_text_draft_missing",
    },
]


def build_strict_rows(analysis_dir: Path, args: argparse.Namespace) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for req in STRICT_FINAL_REQUIREMENTS:
        if req["step"] == "strict_entry_gate":
            artifacts, invalid_artifacts = find_valid_matches(analysis_dir, req["patterns"])
            manifest = read_json(Path(artifacts[0])) if artifacts else {}
            status = "pass" if manifest.get("status") == "pass" and manifest.get("continue_allowed") is True else req["blocked_status"]
            if artifacts and status != "pass":
                status = str(manifest.get("status") or "blocked_strict_entry_gate_not_pass")
                invalid_artifacts.append(f"entry_gate_status={status}")
        elif req["step"] == "strict_final_tables":
            complete, artifacts, final_note = final_table_artifacts_complete(analysis_dir)
            invalid_artifacts = [final_note] if not complete and final_note else []
            status = "pass" if complete else req["blocked_status"]
        elif req["step"] == "strict_candidate_mgf_from_features":
            raw_feature_universe = find_matches(analysis_dir, ["**/mgf_all_features.csv", "**/raw_feature_universe*.csv", "**/step4_msdial_row_level_features.csv"])
            if not raw_feature_universe:
                artifacts, invalid_artifacts = [], []
                status = "pass"
            else:
                artifacts, invalid_artifacts = find_valid_matches(analysis_dir, req["patterns"])
                status = "pass" if artifacts else req["blocked_status"]
        else:
            artifacts, invalid_artifacts = find_valid_matches(analysis_dir, req["patterns"])
            status = "pass" if artifacts else req["blocked_status"]
        rows.append(
            {
                "step": req["step"],
                "purpose": req["purpose"],
                "status": status,
                "required_patterns": ";".join(req["patterns"]),
                "required_artifacts_found": str(len(artifacts)),
                "required_artifacts": ";".join(artifacts[:12]),
                "optional_patterns": "",
                "optional_artifacts_found": str(len(invalid_artifacts)),
                "optional_artifacts": ";".join(invalid_artifacts[:12]),
            }
        )

    route_path = first_match(analysis_dir, ["**/analysis_route.json"])
    route = read_json(route_path)
    if route:
        continue_allowed = route.get("continue_allowed")
        conflicts = route.get("filename_schema_conflicts") or route.get("route_warnings") or []
        if continue_allowed is False:
            rows.append(
                {
                    "step": "strict_route_continue_allowed",
                    "purpose": "Route must allow annotation to continue.",
                    "status": "blocked_route_continue_allowed_false",
                    "required_patterns": "**/analysis_route.json",
                    "required_artifacts_found": "1",
                    "required_artifacts": str(route_path),
                    "optional_patterns": "",
                    "optional_artifacts_found": "0",
                    "optional_artifacts": ";".join(map(str, conflicts)) if isinstance(conflicts, list) else str(conflicts),
                }
            )

    if args.manual_targets_present:
        artifacts, invalid_artifacts = find_valid_matches(analysis_dir, ["**/target_backsearch_audit.csv"])
        rows.append(
            {
                "step": "strict_manual_target_backsearch",
                "purpose": "Every manual/screenshot/literature target must be back-searched before comparison or final counts.",
                "status": "pass" if artifacts else "blocked_manual_target_backsearch_missing",
                "required_patterns": "**/target_backsearch_audit.csv",
                "required_artifacts_found": str(len(artifacts)),
                "required_artifacts": ";".join(artifacts[:12]),
                "optional_patterns": "",
                "optional_artifacts_found": str(len(invalid_artifacts)),
                "optional_artifacts": ";".join(invalid_artifacts[:12]),
            }
        )

    if args.beyond_manual_required or args.manual_targets_present:
        artifacts, invalid_artifacts = find_valid_matches(analysis_dir, ["**/beyond_manual_candidates.csv"])
        rows.append(
            {
                "step": "strict_beyond_manual_candidates",
                "purpose": "When a reference table exists, the workflow SHOULD also report defensible candidates beyond it. This is a coverage-enhancement claim, not a base deliverable: its absence warns (cannot claim broader-than-reference coverage) but must not zero the main/supplementary/do-not-report tables.",
                "status": "pass" if artifacts else "warn_beyond_manual_candidates_missing",
                "required_patterns": "**/beyond_manual_candidates.csv",
                "required_artifacts_found": str(len(artifacts)),
                "required_artifacts": ";".join(artifacts[:12]),
                "optional_patterns": "",
                "optional_artifacts_found": str(len(invalid_artifacts)),
                "optional_artifacts": ";".join(invalid_artifacts[:12]),
            }
        )

    if args.peakview_required:
        complete, artifacts, note = peakview_candidate_xic_complete(analysis_dir)
        rows.append(
            {
                "step": "strict_peakview_candidate_xic_review",
                "purpose": "When PeakView is required or claimed, TIC-only evidence is insufficient; candidate-level XIC export, screenshot, or filled review must exist.",
                "status": "pass" if complete else "blocked_peakview_candidate_xic_missing",
                "required_patterns": "**/peakview_manual_review*.csv;**/*peakview*xic*;**/peakview_current_status.csv",
                "required_artifacts_found": str(len(artifacts)),
                "required_artifacts": ";".join(artifacts[:12]),
                "optional_patterns": "",
                "optional_artifacts_found": "0",
                "optional_artifacts": note,
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Create workflow gate manifest for an LC-MS/MS analysis directory.")
    parser.add_argument("--analysis-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--manual-targets-present", action="store_true")
    parser.add_argument("--feature-table-required", action="store_true")
    parser.add_argument("--high-recall-required", action="store_true")
    parser.add_argument("--beyond-manual-required", action="store_true")
    parser.add_argument("--independent-discovery-required", action="store_true")
    parser.add_argument("--peakview-required", action="store_true", help="Require candidate-level PeakView XIC/manual review evidence.")
    parser.add_argument("--strict-final", action="store_true", help="Apply strict final-reporting gates.")
    parser.add_argument("--fail-on-blocked", action="store_true", help="Exit with code 2 when any gate is blocked.")
    args = parser.parse_args()

    auto_manual_targets = discover_manual_target_inputs(args.analysis_dir, args.out_dir)
    if auto_manual_targets:
        args.manual_targets_present = True
        args.beyond_manual_required = True

    rows: list[dict[str, str]] = []
    for gate in GATES:
        required = find_matches(args.analysis_dir, gate["required"])
        optional = find_matches(args.analysis_dir, gate["optional"])
        status = "pass" if required else "blocked_missing_required_artifact"
        if gate["step"] == "step1_intake" and status == "pass":
            entry_manifest = read_json(first_match(args.analysis_dir, ["**/strict_entry_gate_manifest.json"]))
            if entry_manifest and entry_manifest.get("status") != "pass":
                status = str(entry_manifest.get("status") or "blocked_strict_entry_gate_not_pass")
        if gate["step"] == "step5_candidate_universe" and args.manual_targets_present:
            target_audit = find_matches(args.analysis_dir, ["**/target_backsearch_audit.csv"])
            if not target_audit:
                status = "blocked_manual_target_backsearch_missing"
        if gate["step"] == "step5_candidate_universe" and args.high_recall_required:
            high_recall = find_matches(args.analysis_dir, ["**/high_recall_targets.csv", "**/feature_first_fresh_initial_screening_candidates.csv"])
            target_audit = find_matches(args.analysis_dir, ["**/target_backsearch_audit.csv"])
            if not high_recall:
                status = "blocked_high_recall_targets_missing"
            elif args.manual_targets_present and not target_audit:
                status = "blocked_high_recall_backsearch_missing"
        if gate["step"] == "step5_candidate_universe" and args.independent_discovery_required:
            independent = find_matches(
                args.analysis_dir,
                [
                    "**/independent_candidate_universe.csv",
                    "**/mgf_all_features.csv",
                    "**/mgf_rule_matches_scored.csv",
                    "**/step6_candidate_evidence_matrix.csv",
                    "**/feature_first_fresh_initial_screening_candidates.csv",
                ],
            )
            if not independent:
                status = "blocked_independent_discovery_missing"
        if gate["step"] == "step7_final_gates_and_outputs" and args.beyond_manual_required:
            # beyond_manual candidates are a coverage-enhancement layer, not a base
            # final-output deliverable. If the base step7 artifacts are present
            # (status already pass), a missing beyond_manual set downgrades to a
            # non-fatal warning instead of zeroing the manuscript tables.
            beyond_manual = find_matches(args.analysis_dir, ["**/beyond_manual_candidates.csv"])
            if not beyond_manual and status == "pass":
                status = "warn_beyond_manual_candidates_missing"
        if gate["step"] == "step4_feature_and_peak_evidence" and args.feature_table_required:
            feature_outputs = find_matches(
                args.analysis_dir,
                [
                    "**/feature_mgf_ms2_link_summary.json",
                    "**/feature_table_qc_summary.json",
                    "**/*feature*table*.csv",
                    "**/feature_first_fresh_initial_screening_candidates.csv",
                    "**/eic_peak_image_summary.json",
                    "**/feature_peak_evidence_audit.csv",
                ],
            )
            if feature_outputs:
                status = "pass"
            else:
                status = "blocked_feature_table_missing"
        rows.append(
            {
                "step": gate["step"],
                "purpose": gate["purpose"],
                "status": status,
                "required_patterns": ";".join(gate["required"]),
                "required_artifacts_found": str(len(required)),
                "required_artifacts": ";".join(required[:12]),
                "optional_patterns": ";".join(gate["optional"]),
                "optional_artifacts_found": str(len(optional)),
                "optional_artifacts": ";".join(optional[:12]),
            }
        )

    if args.strict_final:
        rows.extend(build_strict_rows(args.analysis_dir, args))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.out_dir / "workflow_gate_manifest.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    def is_fatal(status: str) -> bool:
        return status != "pass" and not status.startswith("warn_")

    fatal_rows = [row for row in rows if is_fatal(row["status"])]
    warn_rows = [row for row in rows if row["status"].startswith("warn_")]
    beyond_manual_ok = not any(
        "beyond_manual" in row["status"] for row in rows if row["status"] != "pass"
    )
    summary = {
        "analysis_dir": str(args.analysis_dir),
        "gate_count": len(rows),
        "pass_count": sum(1 for row in rows if row["status"] == "pass"),
        "blocked_count": len(fatal_rows),
        "blocked_steps": [row["step"] for row in fatal_rows],
        "blocked_statuses": [
            {"step": row["step"], "status": row["status"]}
            for row in fatal_rows
        ],
        "warn_count": len(warn_rows),
        "warn_statuses": [
            {"step": row["step"], "status": row["status"]}
            for row in warn_rows
        ],
        "strict_final": args.strict_final,
        "final_reporting_allowed": not fatal_rows,
        "beyond_reference_coverage_claim_allowed": beyond_manual_ok,
        "manual_targets_present": args.manual_targets_present,
        "manual_targets_auto_detected": bool(auto_manual_targets),
        "manual_targets_auto_detected_files": [str(path) for path in auto_manual_targets],
        "feature_table_required": args.feature_table_required,
        "high_recall_required": args.high_recall_required,
        "beyond_manual_required": args.beyond_manual_required,
        "independent_discovery_required": args.independent_discovery_required,
        "peakview_required": args.peakview_required,
    }
    (args.out_dir / "workflow_gate_manifest_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    if args.fail_on_blocked and summary["blocked_count"]:
        return 2
    return 0  # warn_* statuses are non-fatal and do not change the exit code


if __name__ == "__main__":
    raise SystemExit(main())
