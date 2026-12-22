from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


LANDED_STATUSES = {
    "complete",
    "usable_partial",
    "blocked_missing_input",
    "blocked_missing_artifact",
    "blocked_method_or_license",
    "not_used_optional",
}


@dataclass(frozen=True)
class ModuleCapability:
    key: str
    stage: str
    title: str
    action: str
    dependencies: tuple[str, ...]
    scripts: tuple[str, ...]
    expected_artifacts: tuple[str, ...]
    readiness: str
    landing_status: str
    decision: str
    recommended_route: str
    fallback_route: str
    reason: str
    limitation: str
    implementation_status: str
    executor_scope: str
    missing_scripts: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ModuleSpec:
    key: str
    stage: str
    title: str
    action: str
    dependencies: tuple[str, ...]
    scripts: tuple[str, ...]
    expected_artifacts: tuple[str, ...]


MODULE_SPECS: tuple[ModuleSpec, ...] = (
    ModuleSpec(
        "sample_intake",
        "sample_intake",
        "Sample metadata and strict intake",
        "run_intake_gate",
        (),
        ("run_lcmsms_analysis_agent.py", "strict_entry_gate.py"),
        ("lcmsms_agent_state.json", "strict_entry_gate_manifest.json", "analysis_route.json"),
    ),
    ModuleSpec(
        "raw_conversion",
        "raw_conversion",
        "Raw conversion and scan audit",
        "run_raw_conversion",
        ("sample_intake",),
        ("convert_raw_dual_route.py", "audit_dual_conversion.py"),
        ("conversion_manifest.json", "dual_conversion_audit.json", "mzML", "MGF"),
    ),
    ModuleSpec(
        "environment_preflight",
        "environment_preflight",
        "Analysis toolchain preflight",
        "run_environment_preflight",
        ("raw_conversion",),
        ("preflight_analysis_toolchain.py",),
        ("analysis_toolchain_preflight.json",),
    ),
    ModuleSpec(
        "feature_detection",
        "feature_detection",
        "Chromatographic MS1 feature detection",
        "run_feature_detection",
        ("environment_preflight",),
        (
            "extract_openms_feature_table.py",
            "run_primary_feature_extraction.py",
            "audit_feature_table_qc.py",
            "build_feature_detection_overview.py",
        ),
        (
            "openms_features_standard.csv",
            "openms_features.featureXML",
            "openms_feature_detection_manifest.json",
            "feature_detection_overview.png",
            "feature_detection_review_queue.csv",
        ),
    ),
    ModuleSpec(
        "feature_ms2_linkage",
        "feature_ms2_linkage",
        "Peak-boundary MS1-MS2 linkage",
        "run_feature_ms2_linkage",
        ("feature_detection",),
        (
            "link_feature_table_to_mgf.py",
            "build_ms1_ms2_linkage_overview.py",
            "build_ms2_acquisition_gap_list.py",
        ),
        (
            "feature_mgf_ms2_link_audit.csv",
            "ms1_ms2_linkage_overview.png",
            "ms1_ms2_linkage_review_queue.csv",
            "ms2_acquisition_gap_list.csv",
        ),
    ),
    ModuleSpec(
        "target_backsearch",
        "target_backsearch",
        "High-recall target back-search",
        "run_target_backsearch",
        ("feature_ms2_linkage",),
        ("build_high_recall_target_set.py", "target_backsearch_raw_features.py"),
        ("high_recall_targets.csv", "target_backsearch_audit.csv"),
    ),
    ModuleSpec(
        "eic_audit",
        "eic_audit",
        "EIC and peak-reality audit",
        "run_eic_audit",
        ("feature_ms2_linkage",),
        ("extract_eic_peak_images.py", "audit_feature_peak_evidence.py"),
        ("eic_peak_image_audit.csv", "feature_peak_evidence_audit.csv"),
    ),
    ModuleSpec(
        "identity_evidence",
        "identity_evidence",
        "Library, formula, entity, and literature evidence",
        "run_identity_evidence",
        ("feature_ms2_linkage", "eic_audit"),
        (
            "match_public_mgf_library.py",
            "build_candidate_identity_assignment.py",
            "build_pubchem_local_cache.py",
            "search_candidate_literature.py",
            "match_feature_literature_ms_evidence.py",
            "build_substance_reference_evidence.py",
            "build_identity_evidence_overview.py",
        ),
        (
            "public_library_match_manifest.json",
            "putative_identity_table.csv",
            "feature_literature_ms_matches.csv",
            "substance_reference_evidence.csv",
            "identity_evidence_overview.png",
            "identity_evidence_review_queue.csv",
        ),
    ),
    ModuleSpec(
        "scientific_gates",
        "scientific_gates",
        "Conservative scientific evidence gates",
        "run_scientific_gates",
        ("identity_evidence",),
        (
            "audit_precursor_adduct_consistency.py",
            "audit_ms1_ms2_identity_consistency.py",
            "build_peak_coelution_isomer_gate.py",
            "build_plant_tissue_plausibility_gate.py",
            "apply_blank_qc_main_table_gate.py",
            "build_human_like_candidate_review.py",
        ),
        (
            "final_master_blank_qc_gated.csv",
            "human_like_reviewed_master.csv",
            "human_like_candidate_decisions.csv",
            "human_like_candidate_review_summary.json",
        ),
    ),
    ModuleSpec(
        "final_reporting",
        "final_reporting",
        "Result tables and completeness audit",
        "run_final_reporting",
        ("scientific_gates",),
        ("build_workflow_gate_manifest.py", "run_final_lcmsms_pipeline.py"),
        ("final_pipeline_manifest.json", "final_count_ladder.csv", "final_master_evidence_table.csv"),
    ),
)


STAGE_ACTIONS = {spec.stage: spec.action for spec in MODULE_SPECS}
MODULE_ACTIONS = tuple(dict.fromkeys(spec.action for spec in MODULE_SPECS))


def _nonempty_file(value: Any) -> bool:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        return False
    path = Path(str(value))
    return path.is_file() and path.stat().st_size > 0


def _available_request_file(request: dict[str, Any], *keys: str) -> bool:
    return any(_nonempty_file(request.get(key)) for key in keys)


def _stage_readiness(
    stage: str,
    request: dict[str, Any],
    completed: set[str],
    dependencies: Iterable[str],
) -> tuple[str, str]:
    missing_dependencies = [key for key in dependencies if key not in completed]
    if missing_dependencies:
        return "waiting_for_dependency", "waiting_for:" + ",".join(missing_dependencies)
    if stage == "sample_intake":
        required = ("plant", "plant_part", "flower_state", "polarity", "raw_file", "raw_scan_file", "analysis_dir")
        missing = [key for key in required if not str(request.get(key) or "").strip()]
        return ("blocked", "missing_input:" + ",".join(missing)) if missing else ("ready", "required metadata present")
    if stage == "raw_conversion":
        if _available_request_file(request, "mzml") and _available_request_file(request, "mgf"):
            return "ready", "current mzML and MGF are available for audit"
        if not _available_request_file(request, "raw_file"):
            return "blocked", "missing_input:raw_file"
        if str(request.get("raw_file") or "").lower().endswith(".wiff") and not _available_request_file(request, "raw_scan_file"):
            return "blocked", "missing_input:raw_scan_file"
        return "ready", "raw input is available for conversion"
    if stage in {"environment_preflight", "feature_detection", "eic_audit"}:
        return ("ready", "mzML route available") if _available_request_file(request, "mzml") else ("blocked", "missing_input:mzml")
    if stage == "feature_ms2_linkage":
        return ("ready", "MGF route available") if _available_request_file(request, "mgf") else ("blocked", "missing_input:mgf")
    return "ready", "upstream deterministic artifacts are the execution authority"


def assess_module_capabilities(
    record: dict[str, Any] | None,
    *,
    current_stage: str,
    completed_stages: Iterable[str],
    knowledge_base_dir: Path | None = None,
    tools_dir: Path | None = None,
    skill_dir: Path | None = None,
) -> dict[str, Any]:
    record = record or {}
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    completed = set(completed_stages)
    capabilities: list[ModuleCapability] = []
    for spec in MODULE_SPECS:
        scripts_dir = skill_dir / "scripts" if skill_dir else None
        missing_scripts = tuple(
            script
            for script in spec.scripts
            if scripts_dir is not None and not (scripts_dir / script).is_file()
        )
        implementation_status = "implemented" if not missing_scripts else "blocked_missing_script"
        executor_scope = (
            "bounded_intake_controller"
            if spec.stage == "sample_intake"
            else "full_pipeline_orchestrator"
        )
        readiness, reason = _stage_readiness(spec.stage, request, completed, spec.dependencies)
        if spec.stage in completed:
            landing_status = "complete"
            decision = "use_landed_artifacts"
            readiness = "landed"
            reason = "current run records the stage as landed"
        elif readiness == "blocked":
            landing_status = "blocked_missing_input"
            decision = "blocked"
        elif readiness == "waiting_for_dependency":
            landing_status = "blocked_missing_artifact"
            decision = "wait"
        else:
            landing_status = "blocked_missing_artifact"
            decision = "run_now" if spec.stage == current_stage else "wait"

        if missing_scripts:
            readiness = "blocked"
            landing_status = "blocked_missing_artifact"
            decision = "blocked"
            reason = "missing_registered_scripts:" + ",".join(missing_scripts)

        route = "deterministic_skill"
        fallback = ""
        limitation = "AI may select this registered module but cannot create or override its scientific outputs."
        if spec.stage == "feature_detection":
            if _available_request_file(request, "ms_feature_table"):
                route = "accepted_feature_table"
                fallback = "openms"
            else:
                route = "openms"
                fallback = "mzmine_or_msdial_validated_export"
            limitation = "A parameter profile is configuration; feature and peak-shape artifacts decide usability."
        elif spec.stage == "feature_ms2_linkage":
            route = "peak_boundary_rt_mz_scan_audit"
            fallback = "candidate_level_peakview_or_mzml_eic_review"
            limitation = "Missing isolation-window metadata remains visible and prevents overclaiming precursor purity."
        elif spec.stage == "eic_audit":
            route = "mzml_eic"
            fallback = "candidate_level_peakview_review"
            limitation = "mzML EIC is usable partial vendor evidence; PeakView counts only after candidate-level export."
        elif spec.stage == "identity_evidence":
            libraries = list((knowledge_base_dir / "spectral_libraries").glob("*.mgf")) if knowledge_base_dir else []
            route = "experimental_library_then_pubchem_then_literature" if libraries else "pubchem_and_literature_without_library"
            fallback = "family_or_unknown"
            if not libraries:
                landing_status = "usable_partial" if spec.stage == current_stage else landing_status
                reason = "no cataloged experimental MS/MS library; exact-name promotion remains blocked"
            limitation = "Database and literature evidence cannot repair a failed peak or MS1-MS2 link."

        capabilities.append(
            ModuleCapability(
                spec.key,
                spec.stage,
                spec.title,
                spec.action,
                spec.dependencies,
                spec.scripts,
                spec.expected_artifacts,
                readiness,
                landing_status,
                decision,
                route,
                fallback,
                reason,
                limitation,
                implementation_status,
                executor_scope,
                missing_scripts,
            )
        )

    literature_index = (
        knowledge_base_dir / "private_literature_ms_library" / "literature_search.sqlite"
        if knowledge_base_dir
        else None
    )
    literature_index_available = bool(literature_index and literature_index.is_file() and literature_index.stat().st_size > 0)
    literature_index_scripts = ("build_literature_search_index.py", "query_literature_search_index.py")
    literature_index_missing_scripts = tuple(
        script
        for script in literature_index_scripts
        if skill_dir is not None and not (skill_dir / "scripts" / script).is_file()
    )
    capabilities.append(
        ModuleCapability(
            "literature_ms_index_query",
            "identity_evidence",
            "DOI-linked literature MS index retrieval",
            "run_identity_evidence",
            ("feature_ms2_linkage",),
            literature_index_scripts,
            ("literature_search.sqlite", "literature_search_results.json"),
            "ready" if literature_index_available else "blocked",
            "usable_partial" if literature_index_available else "blocked_missing_artifact",
            "use_for_bounded_candidate_retrieval" if literature_index_available else "wait",
            "precursor_window_then_ms2_top_k" if literature_index_available else "build_private_literature_index",
            "public_library_or_family_unknown",
            "four-field literature index available" if literature_index_available else "private literature search index is absent",
            "Indexed literature hits remain tentative and cannot override peak, linkage, or identity gates.",
            "implemented" if not literature_index_missing_scripts else "blocked_missing_script",
            "optional_allowlisted_identity_tool",
            literature_index_missing_scripts,
        )
    )

    blank_qc_available = any(
        key in (record.get("artifacts") or {})
        for key in ("blank_qc_summary", "blank_qc_evidence")
    )
    capabilities.append(
        ModuleCapability(
            "blank_qc_evidence",
            "scientific_gates",
            "Blank and QC evidence",
            "run_scientific_gates",
            ("feature_detection",),
            ("apply_blank_qc_main_table_gate.py",),
            ("blank_qc_summary",),
            "landed" if blank_qc_available else "blocked",
            "complete" if blank_qc_available else "blocked_missing_input",
            "use_landed_artifacts" if blank_qc_available else "continue_with_limits",
            "blank_qc_gate" if blank_qc_available else "conservative_qualitative_mode",
            "add_blank_qc_in_future_acquisition",
            "blank/QC evidence is available" if blank_qc_available else "blank/QC files were not supplied",
            "Without blank/QC, identity evidence may remain high but background-clean and QC-stable claims are forbidden.",
            "implemented",
            "scientific_gate_within_full_pipeline",
            (),
        )
    )

    peakview_available = any(
        key in (record.get("artifacts") or {})
        for key in ("peakview_review", "vendor_xic_export", "peakview_manual_review_evidence")
    )
    capabilities.append(
        ModuleCapability(
            "peakview_vendor_review",
            "eic_audit",
            "Candidate-level PeakView review",
            "run_eic_audit",
            ("feature_ms2_linkage",),
            ("preflight_analysis_toolchain.py", "convert_peakview_review_to_evidence.py"),
            ("candidate_level_vendor_xic",),
            "landed" if peakview_available else "blocked",
            "complete" if peakview_available else "blocked_missing_artifact",
            "use_landed_artifacts" if peakview_available else "use_fallback",
            "peakview_candidate_xic" if peakview_available else "mzml_eic_surrogate",
            "mzml_eic_surrogate",
            "candidate-level vendor evidence is available" if peakview_available else "candidate-level PeakView export is absent",
            "Opening PeakView or exporting TIC alone is not candidate-level peak evidence.",
            "implemented",
            "external_candidate_review_with_mzml_fallback",
            (),
        )
    )

    report = {
        "schema_version": 2,
        "current_stage": current_stage,
        "completed_stages": list(completed_stages),
        "module_count": len(capabilities),
        "modules": [item.to_dict() for item in capabilities],
        "hard_rule": "AI selects only registered module actions; deterministic artifacts and gates decide scientific results.",
        "execution_note": (
            "Only sample intake has a bounded desktop controller in this release. "
            "Other stage actions are executed through the deterministic full-pipeline orchestrator, "
            "which enforces prerequisites and may rerun upstream work."
        ),
    }
    if any(item.landing_status not in LANDED_STATUSES for item in capabilities):
        raise ValueError("module capability report contains an unsupported landing status")
    return report
