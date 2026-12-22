from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .module_registry import STAGE_ACTIONS

PLANNER_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class PlannerStage:
    key: str
    title: str
    scripts: tuple[str, ...]
    expected_artifacts: tuple[str, ...]
    event_markers: tuple[str, ...]
    stop_conditions: tuple[str, ...]


PLANNER_STAGES: tuple[PlannerStage, ...] = (
    PlannerStage(
        "sample_intake",
        "样品入口检查",
        ("run_lcmsms_analysis_agent.py", "strict_entry_gate.py"),
        ("lcmsms_agent_state.json", "strict_entry_gate_manifest.json", "analysis_route.json"),
        ("intake", "entry_gate", "route_inference"),
        ("blocked_missing_sample_metadata", "blocked_invalid_sample_metadata", "entry_gate_not_passed"),
    ),
    PlannerStage(
        "raw_conversion",
        "原始数据转换与审计",
        ("convert_raw_dual_route.py", "audit_dual_conversion.py"),
        ("conversion_manifest.json", "dual_conversion_audit.json", "mzML", "MGF"),
        ("conversion", "raw_qa", "dual_conversion"),
        ("blocked_missing_input", "blocked_missing_artifact", "raw_qa_failed"),
    ),
    PlannerStage(
        "environment_preflight",
        "外部工具预检",
        ("preflight_analysis_toolchain.py",),
        ("analysis_toolchain_preflight.json",),
        ("preflight", "toolchain", "tool_integration"),
        ("blocked_method_or_license", "blocked_missing_artifact"),
    ),
    PlannerStage(
        "feature_detection",
        "色谱特征提取",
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
        ("openms_feature_detection", "feature_detection_checkpoint", "feature_extraction", "feature_table", "mzmine"),
        ("blocked_method_or_license", "blocked_missing_artifact", "feature_table_rejected"),
    ),
    PlannerStage(
        "feature_ms2_linkage",
        "MS1-MS2 同峰关联",
        (
            "link_feature_table_to_mgf.py",
            "build_ms1_ms2_linkage_overview.py",
            "build_ms2_acquisition_gap_list.py",
            "build_peak_first_candidate_universe.py",
            "audit_candidate_to_feature_same_peak.py",
        ),
        (
            "feature_mgf_ms2_link_audit.csv",
            "ms1_ms2_linkage_overview.png",
            "ms1_ms2_linkage_review_queue.csv",
            "ms2_acquisition_gap_list.csv",
            "ms2_targeted_acquisition_top.csv",
            "feature_first_fresh_initial_screening_candidates.csv",
            "candidate_to_feature_ms1_ms2_same_peak_audit.csv",
        ),
        ("feature_ms2_link", "same_peak", "ms1_ms2"),
        ("no_ms2_link", "ambiguous_same_peak_review", "weak_same_peak_review"),
    ),
    PlannerStage(
        "target_backsearch",
        "高召回目标回查",
        ("build_high_recall_target_set.py", "target_backsearch_raw_features.py"),
        ("high_recall_targets.csv", "target_backsearch_audit.csv"),
        ("high_recall", "target_backsearch", "manual_target"),
        ("blocked_missing_input", "blocked_manual_target_coverage_gap"),
    ),
    PlannerStage(
        "eic_audit",
        "EIC 与峰真实性审计",
        ("extract_eic_peak_images.py", "audit_feature_peak_evidence.py"),
        ("eic_peak_image_audit.csv", "feature_peak_evidence_audit.csv"),
        ("eic", "peak_evidence", "peakview"),
        ("blocked_missing_artifact", "no_target_rt_peak", "off_apex_ms2"),
    ),
    PlannerStage(
        "identity_evidence",
        "候选身份证据整合",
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
            "pubchem_local_cache_hits.csv",
            "candidate_literature_matches.csv",
            "feature_literature_ms_matches.csv",
            "substance_reference_evidence.csv",
            "identity_evidence_overview.png",
            "identity_evidence_review_queue.csv",
        ),
        ("identity_assignment", "substance_reference", "pubchem", "literature", "evidence_matrix", "library", "sirius"),
        (
            "blocked_missing_input",
            "blocked_missing_artifact",
            "blocked_external_source_unavailable",
            "screening_only",
            "isomer_unresolved",
        ),
    ),
    PlannerStage(
        "scientific_gates",
        "科学证据硬门控",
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
        ("evidence_gate", "human_like", "blank_qc", "precursor_adduct"),
        ("blocked_step_not_landed", "screening_only", "do_not_report"),
    ),
    PlannerStage(
        "final_reporting",
        "最终表与完整性审计",
        ("build_workflow_gate_manifest.py", "run_final_lcmsms_pipeline.py"),
        ("final_pipeline_manifest.json", "final_count_ladder.csv", "final_master_evidence_table.csv"),
        ("final_reporting", "workflow_gate", "postflight", "final_pipeline"),
        ("blocked_final_tables_missing", "blocked_step_not_landed", "postflight_blocked"),
    ),
)

STAGE_BY_KEY = {stage.key: stage for stage in PLANNER_STAGES}
REQUIRED_REQUEST_FIELDS = (
    "plant",
    "plant_part",
    "flower_state",
    "polarity",
    "raw_file",
    "raw_scan_file",
    "analysis_dir",
)


@dataclass(frozen=True)
class PlannerState:
    schema_version: int
    run_id: str
    run_status: str
    current_stage: str
    current_stage_title: str
    current_module: str
    evidence_gaps: tuple[str, ...]
    blockers: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    allowed_planned_steps: tuple[str, ...]
    target_scripts: tuple[str, ...]
    expected_artifacts: tuple[str, ...]
    stop_conditions: tuple[str, ...]
    completed_stages: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _event_stage(event: dict[str, Any]) -> str:
    text = " ".join(
        str(event.get(key) or "").lower()
        for key in ("step", "message", "status")
    )
    for stage in PLANNER_STAGES:
        if any(marker in text for marker in stage.event_markers):
            return stage.key
    return ""


def _completed_stages(record: dict[str, Any]) -> set[str]:
    artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), dict) else {}
    artifact_keys = {str(key).lower() for key in artifacts}
    completed: set[str] = set()
    if {"lcmsms_agent_state", "strict_entry_gate_manifest", "analysis_route"}.issubset(artifact_keys):
        completed.add("sample_intake")
    if "conversion_manifest" in artifact_keys or {"auto_detected_mzml", "auto_detected_mgf"}.issubset(artifact_keys):
        completed.add("raw_conversion")
    if "final_pipeline_manifest" in artifact_keys and str(record.get("status") or "").lower() == "complete":
        completed.update(stage.key for stage in PLANNER_STAGES)

    completed_statuses = {"pass", "complete", "completed", "usable_partial", "not_used_optional"}
    for event in list(record.get("events") or []):
        if not isinstance(event, dict):
            continue
        status = str(event.get("status") or "").lower()
        if status in completed_statuses:
            stage_key = _event_stage(event)
            if stage_key:
                completed.add(stage_key)
    ordered_prefix: set[str] = set()
    for stage in PLANNER_STAGES:
        if stage.key not in completed:
            break
        ordered_prefix.add(stage.key)
    return ordered_prefix


def derive_planner_state(record: dict[str, Any] | None) -> PlannerState:
    if not record:
        stage = PLANNER_STAGES[0]
        return PlannerState(
            PLANNER_SCHEMA_VERSION,
            "",
            "no_runs",
            stage.key,
            stage.title,
            stage.key,
            ("new_analysis_required",),
            (),
            (),
            (),
            stage.scripts,
            stage.expected_artifacts,
            stage.stop_conditions,
            (),
        )

    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    run_status = str(record.get("status") or "unknown")
    missing = tuple(field for field in REQUIRED_REQUEST_FIELDS if not str(request.get(field) or "").strip())
    completed = _completed_stages(record)
    current = next((stage for stage in PLANNER_STAGES if stage.key not in completed), PLANNER_STAGES[-1])

    events = [event for event in list(record.get("events") or []) if isinstance(event, dict)]
    if run_status == "running" and events:
        active_key = _event_stage(events[-1])
        if active_key:
            current = STAGE_BY_KEY[active_key]
    elif run_status == "paused_review":
        artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), dict) else {}
        active_checkpoint = str(artifacts.get("active_review_checkpoint") or "feature_detection")
        current = STAGE_BY_KEY.get(active_checkpoint, STAGE_BY_KEY["feature_detection"])

    blockers = tuple(str(item)[:240] for item in list(record.get("blockers") or [])[:20])
    if missing:
        current = PLANNER_STAGES[0]
        evidence_gaps = tuple(f"missing_request_field:{field}" for field in missing)
        allowed_actions: tuple[str, ...] = ()
    elif run_status == "paused_review":
        artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), dict) else {}
        active_checkpoint = str(artifacts.get("active_review_checkpoint") or current.key)
        evidence_gaps = (f"user_checkpoint_review_required:{active_checkpoint}",)
        allowed_actions = ()
    elif run_status == "running":
        evidence_gaps = (f"stage_in_progress:{current.key}",)
        allowed_actions = ()
    elif run_status == "complete" and "final_reporting" in completed:
        current = PLANNER_STAGES[-1]
        evidence_gaps = ()
        allowed_actions = ()
    else:
        evidence_gaps = blockers or tuple(f"missing_artifact:{item}" for item in current.expected_artifacts)
        run_mode = str(request.get("run_mode") or "intake_only")
        if current.key == "sample_intake":
            allowed_actions = ("run_intake_gate", "run_full_pipeline")
        else:
            stage_action = STAGE_ACTIONS[current.key]
            allowed_actions = (
                (stage_action, "retry_current_module")
                if blockers and run_mode == "final_pipeline"
                else (stage_action,)
            )

    return PlannerState(
        PLANNER_SCHEMA_VERSION,
        str(record.get("run_id") or ""),
        run_status,
        current.key,
        current.title,
        current.key,
        evidence_gaps,
        blockers,
        allowed_actions,
        (current.key,) if allowed_actions else (),
        current.scripts,
        current.expected_artifacts,
        current.stop_conditions,
        tuple(stage.key for stage in PLANNER_STAGES if stage.key in completed),
    )


def stage_catalog() -> list[dict[str, Any]]:
    return [asdict(stage) for stage in PLANNER_STAGES]
