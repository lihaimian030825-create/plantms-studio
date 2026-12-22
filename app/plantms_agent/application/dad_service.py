from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..dad_guided_search import build_dad_guided_plan, split_values
from ..domain.run_record import RunRecord
from .runtime_port import WorkflowRuntime


class DadService:
    """DAD/PDA source acquisition, wavelength planning, and post-feature linkage."""

    def __init__(self, config: AppConfig, runtime: WorkflowRuntime) -> None:
        self.config = config
        self.runtime = runtime

    def prepare_guided_route(self, record: RunRecord) -> None:
        req = record.request
        out_dir = Path(req.analysis_dir) / "00_dad_guided_target_plan"
        self.runtime.emit_event(record, "dad_targeted", "running", "Build DAD/PDA wavelength-guided target plan")
        summary = build_dad_guided_plan(req.__dict__, out_dir)
        record.artifacts.update({
            "dad_guided_search_summary": str(out_dir / "dad_guided_search_summary.json"),
            "dad_guided_search_plan": str(out_dir / "dad_guided_search_plan.csv"),
            "dad_wavelength_target_catalog": str(out_dir / "dad_wavelength_target_catalog.csv"),
        })
        for source_key, artifact_key in (
            ("dad_peak_audit_csv", "dad_peak_audit"),
            ("dad_ms1_feature_link_audit_csv", "dad_ms1_feature_link_audit"),
            ("dad_ms1_ms2_link_audit_csv", "dad_ms1_ms2_link_audit"),
        ):
            if summary.get(source_key): record.artifacts[artifact_key] = str(summary[source_key])
        route_status = str(summary.get("status") or "")
        if route_status.startswith("blocked_"):
            blocker = f"dad_route:{route_status}"
            if blocker not in record.blockers: record.blockers.append(blocker)
            self.runtime.emit_event(record, "dad_targeted", route_status, "DAD/PDA route did not land; selected wavelengths did not participate in peak analysis", summary)
        else:
            self.runtime.emit_event(record, "dad_targeted", "complete", "DAD/PDA selected-wavelength peak analysis landed", summary)

    def ensure_chromatogram(self, record: RunRecord) -> bool:
        req = record.request
        if req.dad_chromatogram:
            path = Path(req.dad_chromatogram)
            if path.is_file() and path.stat().st_size > 0:
                manifest_path = path.parent / "dad_auto_export_manifest.json"
                manifest: dict[str, Any] = {}
                if manifest_path.is_file():
                    try: manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError): manifest = {}
                csv_text = str(manifest.get("dad_chromatogram_csv") or "")
                cached_csv = Path(csv_text) if csv_text else None
                validated = bool(cached_csv and cached_csv.is_file() and cached_csv.resolve() == path.resolve() and manifest.get("status") == "complete_vendor_com_dad_export" and manifest.get("bridge_process_bitness") == 32)
                if validated:
                    record.artifacts.update({"dad_auto_export_manifest": str(manifest_path), "dad_auto_export_status": str(path.parent / "dad_auto_export_status.csv"), "auto_detected_dad_chromatogram": str(path)})
                self.runtime.emit_event(record, "dad_source", "complete", "Reuse validated PlantMS-DAD-Bridge chromatogram" if validated else "Use supplied DAD/PDA chromatogram CSV", manifest if validated else {"route": "manual_csv", "dad_chromatogram": str(path), "gui_automation_used": False})
                return True
        wavelengths = split_values(req.dad_wavelengths)
        raw_wiff = Path(req.raw_file)
        if not wavelengths or not raw_wiff.is_file() or raw_wiff.suffix.lower() != ".wiff":
            self.runtime.emit_event(record, "dad_source", "blocked_missing_input", "Background DAD/PDA extraction requires a WIFF file and selected wavelengths", {"raw_wiff": str(raw_wiff), "wavelengths": wavelengths, "gui_automation_used": False})
            return False
        out_dir = Path(req.analysis_dir) / "00_dad_background_export"
        command = [str(self.config.python_exe), str(self.config.scripts_dir / "run_analyst_com_dad_export.py"), "--raw-wiff", str(raw_wiff), "--out-dir", str(out_dir), "--wavelengths", ",".join(wavelengths), "--width-nm", "4", "--tools-dir", str(self.config.tools_dir)]
        if self.config.peakview_exe:
            interop = self.config.peakview_exe.parent / "Interop.ExploreDataObjects.dll"
            if interop.is_file(): command.extend(["--interop", str(interop)])
        self.runtime.emit_event(record, "dad_source", "running", "Extract selected DAD/PDA wavelengths through background Analyst COM", {"route": "analyst_com_background", "wavelengths": wavelengths, "gui_automation_used": False})
        result = self.runtime.run_command(record, command, "analyst_com_dad_export")
        manifest_path = out_dir / "dad_auto_export_manifest.json"
        record.artifacts.update({"dad_auto_export_manifest": str(manifest_path), "dad_auto_export_status": str(out_dir / "dad_auto_export_status.csv")})
        manifest: dict[str, Any] = {}
        if manifest_path.is_file():
            try: manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError): manifest = {}
        dad_csv = Path(str(manifest.get("dad_chromatogram_csv") or ""))
        if result.returncode == 0 and manifest.get("status") == "complete_vendor_com_dad_export" and dad_csv.is_file() and dad_csv.stat().st_size > 0:
            req.dad_chromatogram = str(dad_csv)
            record.artifacts["auto_detected_dad_chromatogram"] = str(dad_csv)
            self.runtime.emit_event(record, "dad_source", "complete", "Background Analyst COM DAD/PDA export completed", manifest)
            return True
        status = str(manifest.get("status") or "blocked_missing_artifact")
        record.artifacts["dad_source_status"] = status
        blocker = f"dad_background_export:{status}"
        if blocker not in record.blockers: record.blockers.append(blocker)
        message = "Analyst COM was blocked before DAD/PDA extraction because the vendor installation is unsafe" if status == "blocked_method_or_license" else "Background Analyst COM DAD/PDA export did not produce a usable chromatogram"
        self.runtime.emit_event(record, "dad_source", status, message, manifest or {"returncode": result.returncode, "gui_automation_used": False})
        return False

    def persist_preferences(self, record: RunRecord) -> None:
        req = record.request
        analysis_dir = Path(req.analysis_dir)
        preferences = {
            "schema_version": 2, "discovery_scope": req.discovery_scope,
            "target_compound_classes": split_values(req.target_compound_classes),
            "dad_wavelengths_nm": [int(float(value)) for value in split_values(req.dad_wavelengths)],
            "dad_chromatogram_supplied": bool(req.dad_chromatogram), "dad_chromatogram_available": bool(req.dad_chromatogram),
            "dad_chromatogram_path": req.dad_chromatogram, "dad_background_export_manifest": record.artifacts.get("dad_auto_export_manifest", ""),
            "agent_requested_stage": req.agent_requested_stage, "agent_selected_action": req.agent_selected_action,
            "review_checkpoints": split_values(req.review_checkpoints), "approved_checkpoints": split_values(req.approved_checkpoints),
            "feature_detection_noise_threshold": req.feature_detection_noise_threshold,
            "feature_detection_checkpoint_revision": req.feature_detection_checkpoint_revision,
            "feature_ms2_linkage_ppm_tolerance": req.feature_ms2_linkage_ppm_tolerance,
            "feature_ms2_linkage_rt_tolerance_min": req.feature_ms2_linkage_rt_tolerance_min,
            "feature_ms2_linkage_checkpoint_revision": req.feature_ms2_linkage_checkpoint_revision,
            "identity_evidence_checkpoint_revision": req.identity_evidence_checkpoint_revision,
            "literature_ms1_match_mode": req.literature_ms1_match_mode, "literature_ms1_match_value": req.literature_ms1_match_value,
            "literature_ms2_match_mode": req.literature_ms2_match_mode, "literature_ms2_match_value": req.literature_ms2_match_value,
            "literature_custom_threshold_is_screening_only": req.literature_ms1_match_mode != "ppm" or req.literature_ms2_match_mode != "da",
            "hard_rule": "Target classes prioritize search and review; they do not delete non-target chromatographic features.",
        }
        preferences_path = analysis_dir / "analysis_preferences.json"
        preferences_path.write_text(json.dumps(preferences, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        record.artifacts["analysis_preferences"] = str(preferences_path)
        route_path = analysis_dir / "analysis_route.json"
        if route_path.exists():
            route = json.loads(route_path.read_text(encoding="utf-8")); route["user_analysis_preferences"] = preferences
            route_path.write_text(json.dumps(route, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            record.artifacts["analysis_route"] = str(route_path)

    def complete_after_pipeline(self, record: RunRecord) -> str:
        req = record.request
        if not req.dad_chromatogram: return ""
        analysis_dir = Path(req.analysis_dir)
        feature_table = self.resolve_feature_table(analysis_dir / "final_pipeline_v1")
        if not feature_table.exists() or not req.mgf:
            self.runtime.emit_event(record, "dad_targeted", "blocked", "DAD/PDA file exists, but feature table or MGF is missing after final pipeline", {"dad_chromatogram": req.dad_chromatogram, "feature_table": str(feature_table), "mgf": req.mgf})
            return ""
        out_dir = analysis_dir / "00_dad_guided_target_plan_after_pipeline"
        payload = dict(req.__dict__); payload.update({"ms_feature_table": str(feature_table), "mgf": req.mgf})
        self.runtime.emit_event(record, "dad_targeted", "running", "Link DAD/PDA peaks to MS1 features and MS2 after feature table exists")
        summary = build_dad_guided_plan(payload, out_dir)
        record.artifacts.update({
            "dad_guided_search_summary_after_pipeline": str(out_dir / "dad_guided_search_summary.json"),
            "dad_peak_audit_after_pipeline": str(out_dir / "dad_peak_audit.csv"),
            "dad_ms1_feature_link_audit_after_pipeline": str(out_dir / "dad_ms1_feature_link_audit.csv"),
            "dad_ms1_ms2_link_audit_after_pipeline": str(out_dir / "dad_ms1_ms2_link_audit.csv"),
        })
        self.runtime.emit_event(record, "dad_targeted", "complete", "DAD/PDA post-feature evidence route landed", summary)
        ms2_summary = summary.get("dad_ms1_ms2_link_summary", {}) or {}; ms2_path = str(summary.get("dad_ms1_ms2_link_audit_csv", "") or "").strip()
        if ms2_summary.get("status") == "complete_dad_ms1_ms2_link_audit" and int(ms2_summary.get("ms2_link_count") or 0) > 0 and ms2_path and Path(ms2_path).is_file() and Path(ms2_path).stat().st_size > 0: return ms2_path
        self.runtime.emit_event(record, "dad_targeted", "blocked", "DAD/PDA peaks were parsed, but no DAD peak linked through MS1 to MS2", summary)
        return ""

    @staticmethod
    def resolve_feature_table(pipeline_dir: Path) -> Path:
        manifest_path = pipeline_dir / "final_pipeline_manifest.json"
        if manifest_path.exists():
            try:
                value = str(json.loads(manifest_path.read_text(encoding="utf-8")).get("accepted_chromatographic_feature_table") or "").strip()
                if value and Path(value).is_file(): return Path(value)
            except (OSError, json.JSONDecodeError): pass
        candidates = [pipeline_dir / "01_openms_feature_detection" / "openms_features_standard.csv", pipeline_dir / "01_feature_first_fresh_screening" / "feature_first_fresh_initial_screening_candidates.csv"]
        return next((path for path in candidates if path.is_file()), candidates[0])

