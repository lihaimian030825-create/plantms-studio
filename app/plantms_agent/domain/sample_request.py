from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..dad_guided_search import split_values, target_class_ids
from ..intake_normalizer import ANTHOCYANIN_ALIASES
from ..module_registry import MODULE_ACTIONS, STAGE_ACTIONS
from .workflow_state import REVIEW_CHECKPOINTS


PLANT_CODE_ALIASES = {
    "香橼": "citron", "枸橼": "citron", "香櫞": "citron",
    "citron": "citron", "citrus_medica": "citron",
    "沙棘": "seabuckthorn", "深秋红": "seabuckthorn",
    "sea_buckthorn": "seabuckthorn", "seabuckthorn": "seabuckthorn",
    "嘉宝果": "jaboticaba", "树葡萄": "jaboticaba",
    "jaboticaba": "jaboticaba", "jabuticaba": "jaboticaba",
    "蓝靛果": "bluehoneysuckle", "蓝莓忍冬": "bluehoneysuckle",
    "姑娘果": "physalis", "酸浆": "physalis",
    "桑葚": "mulberry", "蔓越莓": "cranberry",
}

PART_CODE_ALIASES = {
    "果皮": "peel", "表皮": "peel", "皮": "peel",
    "外皮": "peel", "柑橘皮": "peel", "柑橘类的皮": "peel",
    "香橼皮": "peel", "橘皮": "peel",
    "果子": "fruit", "果实": "fruit", "果肉": "pulp",
    "叶": "leaf", "叶片": "leaf", "根": "root", "茎": "stem",
    "枝": "branch", "种子": "seed", "花": "flower", "花瓣": "petal",
}


def canonical_input(value: str, aliases: dict[str, str]) -> str:
    stripped = str(value or "").strip()
    return aliases.get(stripped, stripped)


def canonical_anthocyanin_state(value: str) -> str:
    if str(value or "").strip() in {"unknown", "未知 / 未检测"}:
        return "unknown"
    state = ANTHOCYANIN_ALIASES.get(str(value or "").strip(), "")
    if state == "present":
        return "flower"
    if state == "absent":
        return "nonflower"
    return str(value or "").strip()


def is_dad_wavelength(value: str) -> bool:
    try:
        wavelength = float(value)
    except ValueError:
        return False
    return 190 <= wavelength <= 800


@dataclass
class SampleRequest:
    plant: str
    plant_part: str
    flower_state: str
    polarity: str
    raw_file: str
    raw_scan_file: str
    analysis_dir: str
    mzml: str = ""
    mgf: str = ""
    mdmsp: str = ""
    run_mode: str = "intake_only"
    discovery_scope: str = "ms_first"
    target_compound_classes: str = "all"
    dad_wavelengths: str = ""
    dad_targets: str = ""
    dad_chromatogram: str = ""
    dad_pda: str = ""
    ms_feature_table: str = ""
    manual_targets: str = ""
    raw_feature_universe: str = ""
    reuse_existing_analysis_inputs: bool = False
    agent_requested_stage: str = ""
    agent_selected_action: str = ""
    review_checkpoints: str = ""
    approved_checkpoints: str = ""
    feature_detection_noise_threshold: str = ""
    feature_detection_checkpoint_revision: int = 0
    feature_ms2_link_audit: str = ""
    feature_ms2_linkage_ppm_tolerance: str = "10"
    feature_ms2_linkage_rt_tolerance_min: str = "0.20"
    feature_ms2_linkage_checkpoint_revision: int = 0
    identity_evidence_checkpoint_revision: int = 0
    literature_ms1_match_mode: str = "ppm"
    literature_ms1_match_value: str = "10"
    literature_ms2_match_mode: str = "da"
    literature_ms2_match_value: str = "0.06"
    analysis_profile: str = "full_evidence"
    ms_match_sources: str = "public,literature"
    quick_online_literature: bool = False
    metadata_ai_enabled: bool | None = None
    sample_name: str = ""
    allow_partial_conversion: bool = False
    optical_time_offset_min: str = ''
    optical_source_mode: str = 'none'

    def __post_init__(self) -> None:
        if self.metadata_ai_enabled is None:
            self.metadata_ai_enabled = self.analysis_profile != "group_ms_match"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SampleRequest":
        text = lambda key, default="": str(payload.get(key, default) or "").strip()
        return cls(
            sample_name=text("sample_name"),
            optical_time_offset_min=text('optical_time_offset_min'),
            optical_source_mode=text('optical_source_mode','none'),
            allow_partial_conversion=str(payload.get('allow_partial_conversion', '')).lower() in {'true', '1', 'yes'},
            plant=canonical_input(text("plant"), PLANT_CODE_ALIASES),
            plant_part=canonical_input(text("plant_part"), PART_CODE_ALIASES),
            flower_state=canonical_anthocyanin_state(text("flower_state")),
            polarity=text("polarity").upper(), raw_file=text("raw_file"),
            raw_scan_file=text("raw_scan_file"), analysis_dir=text("analysis_dir"),
            mzml=text("mzml"), mgf=text("mgf"), mdmsp=text("mdmsp"),
            run_mode=text("run_mode", "intake_only") or "intake_only",
            discovery_scope=text("discovery_scope", "ms_first") or "ms_first",
            target_compound_classes=text("target_compound_classes", text("dad_targets", "all")) or "all",
            dad_wavelengths=text("dad_wavelengths"), dad_targets=text("dad_targets"),
            dad_chromatogram=text("dad_chromatogram"), dad_pda=text("dad_pda"),
            ms_feature_table=text("ms_feature_table"), manual_targets=text("manual_targets"),
            raw_feature_universe=text("raw_feature_universe"),
            reuse_existing_analysis_inputs=bool(payload.get("reuse_existing_analysis_inputs", False)),
            agent_requested_stage=text("agent_requested_stage"), agent_selected_action=text("agent_selected_action"),
            review_checkpoints=text("review_checkpoints"), approved_checkpoints=text("approved_checkpoints"),
            feature_detection_noise_threshold=text("feature_detection_noise_threshold"),
            feature_detection_checkpoint_revision=max(0, int(payload.get("feature_detection_checkpoint_revision", 0) or 0)),
            feature_ms2_link_audit=text("feature_ms2_link_audit"),
            feature_ms2_linkage_ppm_tolerance=text("feature_ms2_linkage_ppm_tolerance", "10") or "10",
            feature_ms2_linkage_rt_tolerance_min=text("feature_ms2_linkage_rt_tolerance_min", "0.20") or "0.20",
            feature_ms2_linkage_checkpoint_revision=max(0, int(payload.get("feature_ms2_linkage_checkpoint_revision", 0) or 0)),
            identity_evidence_checkpoint_revision=max(0, int(payload.get("identity_evidence_checkpoint_revision", 0) or 0)),
            literature_ms1_match_mode=text("literature_ms1_match_mode", "ppm") or "ppm",
            literature_ms1_match_value=text("literature_ms1_match_value", "10") or "10",
            literature_ms2_match_mode=text("literature_ms2_match_mode", "da") or "da",
            literature_ms2_match_value=text("literature_ms2_match_value", "0.06") or "0.06",
            analysis_profile=text("analysis_profile", "full_evidence") or "full_evidence",
            ms_match_sources=text("ms_match_sources", "public,literature"),
            quick_online_literature=str(payload.get('quick_online_literature', '')).lower() in {'true', '1', 'yes'},
            metadata_ai_enabled=str(payload.get('metadata_ai_enabled', text('analysis_profile', 'full_evidence') != 'group_ms_match')).lower() in {'true', '1', 'yes'},
        )

    def validate(self) -> list[str]:
        missing: list[str] = []
        if self.optical_source_mode not in {'none','csv','wiff_auto'}:
            missing.append('optical_source_mode:unsupported')
        if self.optical_source_mode=='wiff_auto' and not self.raw_file.lower().endswith('.wiff'):
            missing.append('optical_source_mode:requires_wiff')
        if self.optical_source_mode=='csv' and not self.dad_chromatogram:
            missing.append('dad_chromatogram:required_for_csv_mode')
        if self.optical_time_offset_min:
            try:
                if not math.isfinite(float(self.optical_time_offset_min)):raise ValueError
            except ValueError:missing.append('optical_time_offset_min:must_be_finite')
        if self.dad_chromatogram and self.analysis_profile=='group_ms_match':
            if not self.dad_wavelengths or any(not is_dad_wavelength(x) for x in split_values(self.dad_wavelengths)):
                missing.append('dad_wavelengths:must_be_numeric_190_to_800')
        if self.allow_partial_conversion:
            if self.analysis_profile != 'group_ms_match' or self.run_mode != 'final_pipeline':
                missing.append('partial_conversion:quick_screening_only')
            if self.reuse_existing_analysis_inputs or any((self.mzml, self.mgf, self.ms_feature_table, self.feature_ms2_link_audit)):
                missing.append('partial_conversion:requires_fresh_raw_analysis')
        if self.analysis_profile not in {"full_evidence", "group_ms_match"}:
            missing.append("analysis_profile:unsupported")
        if self.analysis_profile == "group_ms_match" and self.run_mode != "intake_only":
            selected_sources = set(split_values(self.ms_match_sources))
            if not selected_sources or not selected_sources <= {"public", "literature"}:
                missing.append("ms_match_sources:select_public_and_or_literature")
            if self.discovery_scope != "ms_first":
                missing.append("group_ms_match:requires_ms_first")
            if self.literature_ms1_match_mode != "ppm" or self.literature_ms2_match_mode != "da":
                missing.append("group_ms_match:requires_ppm_and_da")
            if self.review_checkpoints:
                missing.append("group_ms_match:legacy_checkpoints_not_supported")
        for name in ("plant", "plant_part", "flower_state", "polarity", "raw_file", "raw_scan_file", "analysis_dir"):
            if not getattr(self, name):
                missing.append(name)
        allowed_states = {"flower", "nonflower", "unknown"} if self.analysis_profile == "group_ms_match" else {"flower", "nonflower"}
        if self.flower_state not in allowed_states: missing.append("flower_state:invalid_for_selected_route")
        if self.polarity not in {"POS", "NEG"}: missing.append("polarity:must_be_POS_or_NEG")
        if self.run_mode not in {"intake_only", "final_pipeline", "demo"}: missing.append("run_mode:must_be_intake_only_final_pipeline_or_demo")
        if self.discovery_scope not in {"ms_first", "dad_targeted", "parallel"}: missing.append("discovery_scope:must_be_ms_first_dad_targeted_or_parallel")
        if self.agent_requested_stage and self.agent_requested_stage not in STAGE_ACTIONS: missing.append("agent_requested_stage:unregistered")
        if self.agent_selected_action and self.agent_selected_action not in set(MODULE_ACTIONS) | {"run_full_pipeline", "retry_current_module"}: missing.append("agent_selected_action:unregistered")
        for field_name, values in (("review_checkpoints", REVIEW_CHECKPOINTS), ("approved_checkpoints", REVIEW_CHECKPOINTS)):
            unknown = sorted(set(split_values(getattr(self, field_name))) - values)
            if unknown: missing.append(f"{field_name}:unknown:{','.join(unknown)}")
        if self.feature_detection_noise_threshold:
            try:
                if float(self.feature_detection_noise_threshold) <= 0: raise ValueError
            except ValueError: missing.append("feature_detection_noise_threshold:must_be_positive_number")
        for name in ("feature_ms2_linkage_ppm_tolerance", "feature_ms2_linkage_rt_tolerance_min"):
            try:
                if float(getattr(self, name)) <= 0: raise ValueError
            except ValueError: missing.append(f"{name}:must_be_positive_number")
        modes = {"literature_ms1_match_mode": {"ppm", "decimal_places", "leading_three"}, "literature_ms2_match_mode": {"da", "decimal_places", "leading_three"}}
        for name, allowed in modes.items():
            if getattr(self, name) not in allowed: missing.append(f"{name}:unsupported")
        for mode_name, value_name in (("literature_ms1_match_mode", "literature_ms1_match_value"), ("literature_ms2_match_mode", "literature_ms2_match_value")):
            try:
                value = float(getattr(self, value_name))
                if not math.isfinite(value) or (getattr(self, mode_name) == "leading_three" and value != 3) or (getattr(self, mode_name) == "decimal_places" and (not value.is_integer() or not 0 <= value <= 6)) or (getattr(self, mode_name) in {"ppm", "da"} and value <= 0): raise ValueError
            except ValueError: missing.append(f"{value_name}:invalid_for_{getattr(self, mode_name)}")
        selected = {value.lower() for value in split_values(self.target_compound_classes)}
        valid = set(target_class_ids()) | {"all"}
        if not selected: missing.append("target_compound_classes:at_least_one_required")
        elif selected - valid: missing.append(f"target_compound_classes:unknown:{','.join(sorted(selected - valid))}")
        if self.discovery_scope in {"dad_targeted", "parallel"}:
            values = split_values(self.dad_wavelengths)
            if not values: missing.append("dad_wavelengths:required_for_dad_route")
            elif any(not is_dad_wavelength(value) for value in values): missing.append("dad_wavelengths:must_be_numeric_190_to_800")
        return missing
