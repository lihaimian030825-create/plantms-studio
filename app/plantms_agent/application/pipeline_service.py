from __future__ import annotations

import json
import uuid
from pathlib import Path

from ..config import AppConfig
from ..domain.run_record import RunRecord
from ..knowledge_base import LiteratureKnowledgeBase
from .conversion_service import ConversionService
from .input_resolver import AnalysisInputResolver
from .private_literature_service import PrivateLiteratureLibraryService
from .runtime_port import WorkflowRuntime


class PipelineService:
    """Build and execute the deterministic LC-MS/MS evidence pipeline."""

    REQUIRED_FINAL_OUTPUTS = (
        "final_master_evidence_table.csv",
        "final_count_ladder.csv",
        "08_final_reporting_tables/supplementary_review.csv",
        "08_final_reporting_tables/final_reporting_tables_summary.json",
        "08b_review_priority_queue/review_priority_queue.csv",
        "08b_review_priority_queue/review_priority_summary.json",
        "09_final_table_image/final_reporting_table.png",
        "09_final_table_image/final_reporting_table_image_source.csv",
    )

    def __init__(
        self,
        config: AppConfig,
        runtime: WorkflowRuntime,
        resolver: AnalysisInputResolver,
        conversion: ConversionService,
        private_literature: PrivateLiteratureLibraryService,
    ) -> None:
        self.config = config
        self.runtime = runtime
        self.resolver = resolver
        self.conversion = conversion
        self.private_literature = private_literature

    def _resolve_existing(self, record: RunRecord) -> None:
        for key, value in self.resolver.resolve(record.request).items():
            setattr(record.request, key, value)
            record.artifacts[f"auto_detected_{key}"] = value

    def build_command(self, record: RunRecord, out_dir: Path, *, stop_after: str = "") -> list[str]:
        if record.artifacts.get('rematch_parent_run_id'):
            if stop_after:
                raise ValueError('rematch_has_no_upstream_checkpoint')
            return json.loads(record.artifacts['rematch_command_json'])
        req = record.request
        analysis_dir = Path(req.analysis_dir)
        if req.analysis_profile == "group_ms_match":
            if stop_after:
                raise ValueError("group_screening_has_no_legacy_identity_checkpoint")
            return self.build_group_command(record, out_dir)
        if not req.mdmsp and req.mgf:
            self.conversion.build_review_msp(record)
        command = [
            str(self.config.python_exe), str(self.config.scripts_dir / "run_final_lcmsms_pipeline.py"),
            "--analysis-dir", str(analysis_dir), "--out-dir", str(out_dir),
            "--agent-state", str(analysis_dir / "lcmsms_agent_state.json"),
            "--entry-gate-manifest", str(analysis_dir / "00_strict_entry_gate" / "strict_entry_gate_manifest.json"),
            "--raw-file", req.raw_file, "--mdmsp", req.mdmsp, "--polarity", req.polarity,
            "--mgf", req.mgf, "--mzml", req.mzml, "--tools-dir", str(self.config.tools_dir),
            "--pubchem-cache-db", str(self.config.pubchem_cache_db), "--pubchem-online", "--pubchem-include-ms",
            "--pubchem-max-rows", "200", "--literature-online", "--literature-max-candidates", "50",
            "--target-classes", req.target_compound_classes,
            "--literature-ms1-match-mode", req.literature_ms1_match_mode,
            "--literature-ms1-match-value", req.literature_ms1_match_value,
            "--literature-ms2-match-mode", req.literature_ms2_match_mode,
            "--literature-ms2-match-value", req.literature_ms2_match_value,
        ]
        library_dir = self.config.knowledge_base_dir / "spectral_libraries"
        libraries = sorted(library_dir.glob("*.mgf")) if library_dir.exists() else []
        if libraries: command.extend(["--public-msms-libraries", *[str(path) for path in libraries]])
        self.private_literature.attach(record, command, out_dir)
        if self.config.mzmine_batch_template: command.extend(["--mzmine-batch-template", str(self.config.mzmine_batch_template)])
        if self.config.sirius_exe and self.config.sirius_exe.is_file(): command.extend(["--sirius-exe", str(self.config.sirius_exe)])
        route_targets = self.prepare_route_targets(record)
        if route_targets: command.extend(["--targets", route_targets])
        for flag, value in (
            ("--manual-targets", req.manual_targets), ("--feature-table", req.ms_feature_table),
            ("--feature-ms2-link-audit", req.feature_ms2_link_audit),
            ("--raw-feature-universe", req.raw_feature_universe), ("--dad-pda", req.dad_pda),
        ):
            if value: command.extend([flag, value])
        if stop_after: command.extend(["--stop-after", stop_after])
        return command

    def build_group_command(self, record: RunRecord, out_dir: Path) -> list[str]:
        req = record.request
        analysis_dir = Path(req.analysis_dir)
        execution_id = uuid.uuid4().hex
        record.artifacts["group_execution_id"] = execution_id
        command = [
            str(self.config.python_exe), str(self.config.scripts_dir / "run_group_ms_screening.py"),
            "--analysis-dir", str(analysis_dir), "--out-dir", str(out_dir),
            "--agent-state", record.artifacts.get('rematch_agent_state') or str(analysis_dir / "lcmsms_agent_state.json"),
            "--entry-gate-manifest", record.artifacts.get('rematch_entry_gate') or str(analysis_dir / "00_strict_entry_gate" / "strict_entry_gate_manifest.json"),
            "--raw-file", req.raw_file, "--mgf", req.mgf, "--polarity", req.polarity,
            "--match-sources", req.ms_match_sources,
            "--execution-id", execution_id,
            "--ppm", req.literature_ms1_match_value,
            "--fragment-tolerance-da", req.literature_ms2_match_value,
            '--target-classes',req.target_compound_classes,
        ]
        selected = set(req.ms_match_sources.split(","))
        if req.optical_source_mode=='wiff_auto':
            command+=['--optical-from-wiff','--optical-raw-file',record.artifacts.get('conversion_staged_raw') or req.raw_file]
        if req.allow_partial_conversion:
            command += ['--conversion-manifest', record.artifacts['conversion_manifest']]
        if "public" in selected:
            library_dir = self.config.knowledge_base_dir / "spectral_libraries"
            libraries = sorted(library_dir.glob("*.mgf")) if library_dir.exists() else []
            if libraries:
                command.extend(["--public-msms-libraries", *[str(path) for path in libraries]])
        if "literature" in selected:
            self.private_literature.attach(record, command, out_dir)
        for flag, value in (("--mzml", req.mzml), ("--feature-table", req.ms_feature_table),
                            ("--feature-ms2-link-audit", req.feature_ms2_link_audit),
                            ('--dad-chromatogram',req.dad_chromatogram),
                            ('--dad-wavelengths',req.dad_wavelengths),
                            ('--optical-time-offset-min',req.optical_time_offset_min),
                            ("--openms-noise-threshold-int", req.feature_detection_noise_threshold)):
            if value:
                command.extend([flag, value])
        return command

    def run(self, record: RunRecord) -> None:
        req = record.request
        group_screening = req.analysis_profile == "group_ms_match"
        analysis_dir = Path(req.analysis_dir)
        out_dir = analysis_dir / ("group_ms_pipeline_v1" if group_screening else "final_pipeline_v1")
        rematch = bool(record.artifacts.get('rematch_parent_run_id'))
        if not rematch:
            self._resolve_existing(record)
        if not group_screening and not req.mdmsp and req.mgf: self.conversion.build_review_msp(record)
        required_inputs = ("mzml", "mgf") if group_screening else ("mzml", "mgf", "mdmsp")
        if rematch:
            required_inputs = ('mgf', 'feature_ms2_link_audit')
        missing = [name for name in required_inputs if not getattr(req, name)]
        if missing:
            record.blockers.extend([f"missing_final_input:{name}" for name in missing])
            self.runtime.emit_event(record, "conversion", "needs_user", "完整分析缺少必要输入：mzML/MGF可由WIFF转换，MSP可由当前MGF生成review-only兜底", {"missing": missing, "analysis_dir": str(analysis_dir)})
            self.runtime.set_run_status(record, "needs_user", "缺少final pipeline必要输入")
            return
        manifest_path = out_dir / "final_pipeline_manifest.json"
        manifest_before = self._file_signature(manifest_path)
        result = self.runtime.run_pipeline_command(record, self.build_command(record, out_dir), "final_pipeline")
        record.artifacts["final_pipeline_manifest"] = str(manifest_path)
        if result.returncode != 0:
            record.blockers.append("final_pipeline_failed")
            self.runtime.emit_event(record, "final_pipeline", "failed", "Final pipeline command failed", {"returncode": result.returncode})
            self.runtime.set_run_status(record, "failed", "Final pipeline failed")
            return
        manifest_after = self._file_signature(manifest_path)
        if manifest_after is None:
            self._invalid_output(record, "final_pipeline_manifest_missing", "分析程序已退出，但未生成最终清单，不能标记完成")
            return
        if manifest_before is not None and manifest_before == manifest_after:
            self._invalid_output(record, "final_pipeline_manifest_stale", "本次分析未更新最终清单，不能使用旧结果标记完成")
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._invalid_output(record, "final_pipeline_manifest_invalid", f"最终清单无法读取：{exc}")
            return
        if not isinstance(manifest, dict):
            self._invalid_output(record, "final_pipeline_manifest_invalid", "最终清单格式错误，不能标记完成")
            return
        if any(not isinstance(manifest.get(key), list) for key in ("landing_blockers", "postflight_blockers")):
            self._invalid_output(record, "final_pipeline_gates_missing", "最终清单缺少有效的完成校验信息")
            return
        blockers = manifest["landing_blockers"] + manifest["postflight_blockers"]
        if blockers:
            record.blockers.extend([str(item) for item in blockers])
            self.runtime.emit_event(record, "final_pipeline", "blocked", "最终校验未通过", {"blockers": blockers})
            self.runtime.set_run_status(record, "blocked", "最终校验未通过，请查看阻断原因")
            return
        expected_status = "complete_group_ms_screening" if group_screening else "complete_postflight_verified"
        verified = (manifest.get("group_screening_complete") is True and manifest.get("final_reporting_allowed") is False and manifest.get("exact_identity_confirmed") is False) if group_screening else manifest.get("final_reporting_allowed") is True
        if manifest.get("status") != expected_status or not verified:
            self._invalid_output(record, "final_pipeline_not_verified", "最终结果尚未通过完整校验，不能标记完成")
            return
        required_outputs = ("group_ms_matches.csv", "final_master_evidence_table.csv", "08b_review_priority_queue/review_priority_queue.csv", "unmatched_or_unusable_features.csv") if group_screening else self.REQUIRED_FINAL_OUTPUTS
        missing_outputs = [
            name for name in required_outputs
            if not (out_dir / name).is_file() or (out_dir / name).stat().st_size == 0
        ]
        if missing_outputs:
            self._invalid_output(record, "final_pipeline_outputs_missing", "最终结果缺失或为空：" + ", ".join(missing_outputs))
            return
        self.runtime.import_pipeline_steps(record, manifest)
        self.runtime.emit_event(record, "final_pipeline", "complete", "最终清单与必需结果文件已通过完整性检查")

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int] | None:
        try:
            info = path.stat()
            return (info.st_mtime_ns, info.st_size) if path.is_file() else None
        except FileNotFoundError:
            return None

    def _invalid_output(self, record: RunRecord, reason: str, message: str) -> None:
        record.blockers.append(reason)
        self.runtime.emit_event(record, "final_pipeline", "failed", message, {"reason": reason})
        self.runtime.set_run_status(record, "failed", message)

    def prepare_route_targets(self, record: RunRecord) -> str:
        req = record.request
        out_dir = Path(req.analysis_dir) / "00_auto_route_knowledge_targets"
        kb = LiteratureKnowledgeBase(self.config.knowledge_base_dir)
        target_csv, summary = kb.export_targets_for_route(req.plant, req.plant_part, req.polarity, out_dir, skill_target_csv=self.config.skill_dir / "references" / "plant_literature_targets.csv")
        record.artifacts["auto_route_knowledge_targets_summary"] = str(out_dir / "auto_route_knowledge_targets_summary.json")
        if target_csv:
            record.artifacts["auto_route_knowledge_targets"] = str(target_csv)
            self.runtime.emit_event(record, "knowledge_targets", "complete", "Auto-selected route knowledge targets for raw back-search", summary)
            return str(target_csv)
        self.runtime.emit_event(record, "knowledge_targets", "not_used_optional", "No route knowledge targets matched this sample", summary)
        return ""

    def import_steps(self, record: RunRecord, manifest: dict[str, object]) -> None:
        for raw_step in manifest.get("steps", []):
            if not isinstance(raw_step, dict):
                continue
            name = str(raw_step.get("step", "pipeline_step"))
            status = str(raw_step.get("status", "unknown"))
            event_status = "complete" if status == "pass" else status
            details = {
                key: raw_step.get(key, "")
                for key in (
                    "log",
                    "expected_artifact",
                    "actual_artifact",
                    "route_manifest",
                    "reason",
                )
                if raw_step.get(key, "") not in ("", None)
            }
            message = str(raw_step.get("reason") or f"Final pipeline step: {status}")
            self.runtime.emit_event(record, name, event_status, message, details)
