from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import AppConfig
from .provenance import execution_provenance
from .application.run_repository import RunRepository
from .application.quick_online_literature import QuickOnlineLiterature
from .application.run_lock import RunBusyError, run_operation_lock
from .application.cancellation import RunCancelled
from .application.input_resolver import AnalysisInputResolver
from .application.conversion_service import ConversionService
from .application.dad_service import DadService
from .application.checkpoint_service import CheckpointService
from .application.checkpoint_review_service import CheckpointReviewService
from .application.command_service import CommandService
from .application.private_literature_service import PrivateLiteratureLibraryService
from .application.report_package_service import ReportPackageService
from .application.pipeline_service import PipelineService
from .application.library_rematch_service import LibraryRematchService
from .application.run_preparation_service import RunPreparationService, METADATA_BLOCKERS
from .domain.run_record import RunRecord
from .domain.sample_request import (
    SampleRequest as DomainSampleRequest,
    canonical_anthocyanin_state as domain_canonical_anthocyanin_state,
    canonical_input as domain_canonical_input,
    is_dad_wavelength as domain_is_dad_wavelength,
)
from .infrastructure.process_executor import ProcessExecutor


# Compatibility re-export for existing UI, tests, and integrations.
SampleRequest = DomainSampleRequest
canonical_input = domain_canonical_input
canonical_anthocyanin_state = domain_canonical_anthocyanin_state
_is_dad_wavelength = domain_is_dad_wavelength


class PlantMSAgent:
    def __init__(self, config: AppConfig | None = None, *, process_executor: ProcessExecutor | None = None) -> None:
        self.config = config or AppConfig.load()
        self.execution_provenance=execution_provenance(self.config)
        self._execution_threads={}
        self._execution_guard=threading.Lock()
        self.process_executor = process_executor or ProcessExecutor()
        self.command_service = CommandService(self, self.process_executor)
        self.run_repository = RunRepository(self.config.run_root)
        self.quick_online = QuickOnlineLiterature(self.config.run_root)
        self.input_resolver = AnalysisInputResolver()
        self.private_literature_service = PrivateLiteratureLibraryService(self.config)
        self.report_package_service = ReportPackageService()
        self.conversion_service = ConversionService(self.config, self.input_resolver, self)
        self.pipeline_service = PipelineService(
            self.config, self, self.input_resolver, self.conversion_service, self.private_literature_service
        )
        self.dad_service = DadService(self.config, self)
        self.checkpoint_service = CheckpointService(self.config, self)
        self.checkpoint_review_service = CheckpointReviewService(self)
        self.run_preparation_service = RunPreparationService(self.config, self)
        self.library_rematch_service = LibraryRematchService(self)
        self.config.run_root.mkdir(parents=True, exist_ok=True)
        self.config.knowledge_base_dir.mkdir(parents=True, exist_ok=True)
        self.recover_stale_runs()

    def recover_stale_runs(self, *, stale_after_seconds: float = 900.0) -> list[str]:
        return self.run_repository.recover_stale(stale_after_seconds=stale_after_seconds)

    def create_run(self, payload: dict[str, Any], background: bool = True) -> RunRecord:
        # Serialize input registration with cache deletion in another task.
        with run_operation_lock(self.config.run_root):
            record = self._create_run_record(payload)
        self._start_execution(record.run_id, background)
        return self.load_run(record.run_id)

    def _create_run_record(self, payload: dict[str, Any]) -> RunRecord:
        request = SampleRequest.from_dict(payload)
        run_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
        run_dir = self.run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        requested_analysis_dir = Path(request.analysis_dir) if request.analysis_dir else None
        default_shared_dir = self.config.run_root / "desktop_run"
        if requested_analysis_dir is None or requested_analysis_dir == default_shared_dir or (
            requested_analysis_dir
            and requested_analysis_dir.exists()
            and (requested_analysis_dir / "lcmsms_agent_state.json").exists()
        ):
            isolated_analysis_dir = run_dir / "analysis"
            isolated_analysis_dir.mkdir(parents=True, exist_ok=True)
            request.analysis_dir = str(isolated_analysis_dir)
        record = RunRecord(run_id=run_id, request=request,**self.execution_provenance)
        # Preserve the user's inputs before conversion/checkpoints replace paths.
        input_fields = (
            "raw_file", "raw_scan_file", "mzml", "mgf", "mdmsp",
            "dad_chromatogram", "dad_pda", "ms_feature_table", "manual_targets",
            "raw_feature_universe", "feature_ms2_link_audit",
        )
        source_manifest = run_dir / "source_inputs.json"
        with source_manifest.open("x", encoding="utf-8") as handle:
            json.dump({"inputs": {
                key: str(Path(getattr(request, key)).resolve())
                for key in input_fields if getattr(request, key)
            }}, handle, ensure_ascii=False, indent=2)
        record.artifacts["source_input_manifest"] = str(source_manifest)
        self._save(record)

        return record

    def find_recent_duplicate(self, payload: dict[str, Any], *, max_age_seconds: float = 600.0) -> RunRecord | None:
        """Return an unfinished run with the same user-controlled inputs."""
        request = SampleRequest.from_dict(payload)
        fingerprint = self._request_fingerprint(request)
        cutoff = time.time() - max_age_seconds
        for summary in self.list_runs():
            if float(summary.get("created_at", 0) or 0) < cutoff:
                break
            if str(summary.get("status") or "") not in {"created", "running", "paused_review", "needs_user", "blocked"}:
                continue
            existing = SampleRequest.from_dict(summary.get("request") or {})
            if self._request_fingerprint(existing) == fingerprint:
                return self.load_run(str(summary["run_id"]))
        return None

    @staticmethod
    def _request_fingerprint(request: SampleRequest) -> str:
        ignored = {
            "analysis_dir",
            "approved_checkpoints",
            "agent_requested_stage",
            "agent_selected_action",
            "feature_detection_checkpoint_revision",
            "feature_ms2_linkage_checkpoint_revision",
            "identity_evidence_checkpoint_revision",
        }
        path_keys = {
            "raw_file",
            "raw_scan_file",
            "mzml",
            "mgf",
            "mdmsp",
            "dad_chromatogram",
            "dad_pda",
            "ms_feature_table",
            "manual_targets",
            "raw_feature_universe",
        }
        payload: dict[str, Any] = {}
        for key, value in request.__dict__.items():
            if key in ignored:
                continue
            text = str(value or "").strip()
            if key in path_keys and text:
                text = str(Path(text)).replace("\\", "/").lower()
            payload[key] = text
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def confirm_metadata_normalization(self, run_id: str, *, background: bool = True) -> RunRecord:
        """Accept a low-confidence routing proposal and continue the same auditable run."""
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self._require_metadata_only_retry(record)
            self.run_preparation_service.confirm_metadata(record)
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    @staticmethod
    def _require_metadata_only_retry(record: RunRecord) -> None:
        if (record.status not in {"needs_user", "blocked", "failed"}
                or not METADATA_BLOCKERS.intersection(record.blockers)
                or set(record.blockers) - METADATA_BLOCKERS):
            raise ValueError("当前任务不在样品信息阻塞阶段，不能用本步重试覆盖后续分析。")
        if record.commands or record.artifacts.get("strict_entry_gate_manifest"):
            raise ValueError("本项目已执行后续步骤；修改样品身份必须新建分析，不能覆盖原结果。")

    def retry_metadata_normalization(self, run_id: str, *, updates: dict[str, str] | None = None,
                                     use_ai: bool = False, background: bool = True) -> RunRecord:
        """Recheck only metadata in this project, never intake/conversion/analysis."""
        if type(use_ai) is not bool:
            raise ValueError("本步AI许可必须明确为是或否")
        changes = dict(updates or {})
        if set(changes) - {"plant", "plant_part", "flower_state"}:
            raise ValueError("本步只能修改植物、部位与花青素状态")
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self._require_metadata_only_retry(record)
            proposed = SampleRequest.from_dict({**record.request.__dict__, **changes, "metadata_ai_enabled": use_ai})
            states = {"flower", "nonflower", "unknown"} if proposed.analysis_profile == "group_ms_match" else {"flower", "nonflower"}
            if not proposed.plant or not proposed.plant_part or proposed.flower_state not in states:
                raise ValueError("请填写植物、部位，并明确花青素状态；不能猜测未知信息。")
            self._event(record, "metadata_retry", "requested", "用户要求仅重试样品信息，不执行下游分析", {
                "before": {key: getattr(record.request, key) for key in ("plant", "plant_part", "flower_state")},
                "after": {key: getattr(proposed, key) for key in ("plant", "plant_part", "flower_state")},
                "ai_allowed": use_ai,
            })
            record.request = proposed
            record.artifacts["metadata_retry_pending"] = "true"
            self._set_status(record, "running", "正在重试样品信息；不执行转换、找峰或匹配")
        retry_config = self.config
        if background:
            threading.Thread(target=self._retry_metadata_only, args=(run_id, retry_config), daemon=True).start()
        else:
            self._retry_metadata_only(run_id, retry_config)
        return self.load_run(run_id)

    def _retry_metadata_only(self, run_id: str, retry_config: AppConfig) -> None:
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            if record.artifacts.get("metadata_retry_pending") != "true":
                return
            try:
                ready = RunPreparationService(retry_config, self).normalize_metadata(record, force=True)
                if ready:
                    record.blockers = ["metadata_ready_to_continue"]
                    self._set_status(record, "needs_user", "样品信息检查通过；点击继续分析才启动下一步")
            except Exception as exc:
                record.blockers = ["blocked_ai_metadata_normalization_failed"]
                self._set_status(record, "needs_user", f"样品信息重试失败：{type(exc).__name__}；可修改后重试")
            finally:
                record.artifacts.pop("metadata_retry_pending", None)
                self._save(record)

    def continue_after_metadata_check(self, run_id: str, *, background: bool = True) -> RunRecord:
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self._require_metadata_only_retry(record)
            if record.blockers != ["metadata_ready_to_continue"]:
                raise ValueError("样品信息尚未核准，请先重试本步或确认AI建议。")
            record.blockers = []
            self._set_status(record, "running", "用户确认继续分析；重新检查入口与依赖")
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    def resume_after_proteowizard_install(self, run_id: str, *, background: bool = True) -> RunRecord:
        """Recheck the conversion dependency and continue the same run after installation."""
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self.conversion_service.resume_after_dependency_install(record)
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    def _start_execution(self, run_id: str, background: bool) -> None:
        (self.run_dir(run_id)/'.stop-requested').unlink(missing_ok=True)
        if background:
            with self._execution_guard:
                prior=self._execution_threads.get(run_id)
                if prior is not None and prior.is_alive():return
                thread=threading.Thread(target=self.execute_run,args=(run_id,),daemon=True)
                self._execution_threads[run_id]=thread
                thread.start()
        else:
            self.execute_run(run_id)

    def request_stop(self, run_id: str) -> bool:
        record=self.load_run(run_id)
        if record.status not in {'created','running'}:return False
        (self.run_dir(run_id)/'.stop-requested').write_text(str(time.time()),encoding='ascii')
        return True

    def active_run_ids(self):
        with self._execution_guard:
            return [key for key,thread in self._execution_threads.items() if thread.is_alive()]

    def check_stop(self, run_id: str) -> None:
        if (self.run_dir(run_id)/'.stop-requested').exists():
            raise RunCancelled('用户要求停止；未完成输出不作为最终结果')

    def rematch_run(self, run_id: str, *, background: bool = True) -> RunRecord:
        with run_operation_lock(self.config.run_root), run_operation_lock(self.run_dir(run_id)):
            parent = self.load_run(run_id)
            # A double-click must not create competing rematch jobs for one parent.
            for item in self.list_runs():
                if (item.get('artifacts', {}).get('rematch_parent_run_id') == run_id
                        and item.get('status') in {'created', 'running'}):
                    raise ValueError('这个旧任务已有重新匹配正在执行，请打开该任务。')
            child = self.library_rematch_service.prepare(parent)
            child.app_version=self.execution_provenance['app_version']
            child.engine_fingerprint=self.execution_provenance['engine_fingerprint']
            self._save(child)
        self._start_execution(child.run_id, background)
        return self.load_run(child.run_id)

    def resume_feature_detection_checkpoint(
        self,
        run_id: str,
        action: str,
        *,
        noise_threshold: str = "",
        background: bool = True,
    ) -> RunRecord:
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self.checkpoint_review_service.apply_feature_detection(
                record, action, noise_threshold=noise_threshold
            )
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    def resume_feature_ms2_linkage_checkpoint(
        self,
        run_id: str,
        action: str,
        *,
        ppm_tolerance: str = "",
        rt_tolerance_min: str = "",
        background: bool = True,
    ) -> RunRecord:
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self.checkpoint_review_service.apply_feature_ms2_linkage(
                record,
                action,
                ppm_tolerance=ppm_tolerance,
                rt_tolerance_min=rt_tolerance_min,
            )
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    def resume_identity_evidence_checkpoint(
        self,
        run_id: str,
        action: str = "continue",
        *,
        background: bool = True,
    ) -> RunRecord:
        with run_operation_lock(self.run_dir(run_id)):
            record = self.load_run(run_id)
            self.checkpoint_review_service.apply_identity_evidence(record, action)
        self._start_execution(run_id, background)
        return self.load_run(run_id)

    def resume_review_checkpoint(
        self,
        run_id: str,
        action: str,
        *,
        noise_threshold: str = "",
        ppm_tolerance: str = "",
        rt_tolerance_min: str = "",
        background: bool = True,
    ) -> RunRecord:
        record = self.load_run(run_id)
        active = str(record.artifacts.get("active_review_checkpoint") or "feature_detection")
        if active == "feature_detection":
            return self.resume_feature_detection_checkpoint(
                run_id, action, noise_threshold=noise_threshold, background=background
            )
        if active == "feature_ms2_linkage":
            return self.resume_feature_ms2_linkage_checkpoint(
                run_id,
                action,
                ppm_tolerance=ppm_tolerance,
                rt_tolerance_min=rt_tolerance_min,
                background=background,
            )
        if active == "identity_evidence":
            return self.resume_identity_evidence_checkpoint(run_id, action, background=background)
        raise ValueError("unknown_active_review_checkpoint")

    def run_dir(self, run_id: str) -> Path:
        return self.run_repository.run_dir(run_id)

    def state_path(self, run_id: str) -> Path:
        return self.run_repository.state_path(run_id)

    def load_run(self, run_id: str) -> RunRecord:
        return self.run_repository.load(run_id)

    def list_runs(self, *, archived: bool = False) -> list[dict[str, Any]]:
        return self.run_repository.list(archived=archived)

    def execute_run(self, run_id: str) -> None:
        try:
            with run_operation_lock(self.run_dir(run_id)):
                self._execute_run_locked(run_id)
                self.check_stop(run_id)
            # Launch only after the local run has completed and released its lease.
            record = self.load_run(run_id)
            if record.status == 'complete' and record.request.run_mode == 'final_pipeline' and record.request.analysis_profile == 'group_ms_match' and record.request.quick_online_literature:
                try:
                    self.quick_online.start(run_id)
                except (OSError, RuntimeError):
                    pass  # Optional scheduling cannot invalidate completed local results.
        except RunCancelled:
            record=self.load_run(run_id)
            record.blockers=['user_stopped_incomplete_output_not_final']
            self._set_status(record,'cancelled','用户已停止；未完成输出不作为最终结果。')
        except RunBusyError:
            # Do not overwrite the state owned by an existing worker/cleanup.
            return
        except FileNotFoundError:
            return  # A removed project cannot be executed until restored.

    def _execute_run_locked(self, run_id: str) -> None:
        record = self.load_run(run_id)
        if record.artifacts.get('rematch_parent_run_id'):
            if record.status == 'created' and record.artifacts.get('rematch_pending') == 'true':
                self.library_rematch_service.execute(record)
            return  # Never fall through to intake, conversion, or peak detection.
        if record.artifacts.get("metadata_retry_pending") == "true":
            return  # A metadata-only retry must never become a full analysis.
        try:
            self._set_status(record, "running", "Validating request and skill engine")
            self._event(record, "agent", "running", "Validate request and backend engine")
            self._validate_environment(record)
            if (record.request.analysis_profile == "group_ms_match" or record.request.run_mode == "intake_only") and record.status == "blocked":
                return
            if not self._normalize_request_metadata(record):
                return
            self._resolve_existing_analysis_inputs(record)
            missing = record.request.validate()
            if missing:
                record.blockers = missing
                self._event(record, "intake", "needs_user", "Missing or invalid required fields", {"blockers": missing})
                self._set_status(record, "needs_user", "Required fields are missing or invalid")
                return
            if record.request.run_mode == "demo":
                self._run_demo(record)
                self._collect_artifacts(record)
                self._event(record, "agent", "complete", "Demo evaluation completed")
                self._set_status(record, "complete", "Demo evaluation completed")
                return
            self._event(record, "intake", "running", "Run strict sample-intake gate")
            self._run_intake(record)
            if record.status in {"blocked", "failed", "needs_user"}:
                return
            if record.request.run_mode == "intake_only":
                self._event(record, "agent", "complete", "入口检查完成；未转换、未找峰、未匹配库")
                self._set_status(record, "complete", "入口检查完成；未执行样品分析")
                return
            if record.request.discovery_scope in {"dad_targeted", "parallel"}:
                dad_ready = self._ensure_dad_chromatogram(record)
                self._prepare_dad_guided_route(record)
                self._persist_analysis_preferences(record)
                if not dad_ready and record.request.discovery_scope == "dad_targeted":
                    self._set_status(
                        record,
                        "needs_user",
                        "DAD/PDA 后台接口被阻断；请修复 Analyst 安装，或提供手工导出的色谱 CSV。",
                    )
                    return
            else:
                self._persist_analysis_preferences(record)
            if record.request.run_mode == "final_pipeline":
                self._run_conversion_if_needed(record)
                if record.status in {"blocked", "failed", "needs_user"}:
                    return
                group_screening = record.request.analysis_profile == "group_ms_match"
                if not group_screening and self._pause_for_feature_detection_checkpoint(record):
                    return
                if not group_screening and self._pause_for_feature_ms2_linkage_checkpoint(record):
                    return
                if not group_screening and self._pause_for_identity_evidence_checkpoint(record):
                    return
                self._event(record, "pipeline", "running", "Run final LC-MS/MS evidence pipeline")
                self._run_final_pipeline(record)
                if not group_screening and record.status not in {"blocked", "failed", "needs_user"} and record.request.dad_chromatogram:
                    dad_pda = self._complete_dad_guided_route_after_pipeline(record)
                    if dad_pda:
                        record.request.dad_pda = dad_pda
                        self._event(record, "pipeline", "running", "Rerun final pipeline with DAD/PDA evidence")
                        self._run_final_pipeline(record)
            self._collect_artifacts(record)
            if record.status == "running":
                self._event(record, "agent", "complete", "Run completed")
                self._set_status(record, "complete", record.artifacts.get('partial_data_summary') or "Run completed")
        except RunCancelled:
            record.blockers=['user_stopped_incomplete_output_not_final']
            self._set_status(record,'cancelled','用户已停止；未完成输出不作为最终结果。')
        except Exception as exc:  # noqa: BLE001 - UI needs the exact failure string.
            record.blockers.append(type(exc).__name__)
            self._event(record, "agent", "failed", str(exc), {"exception": type(exc).__name__})
            self._set_status(record, "failed", str(exc))

    def _resolve_existing_analysis_inputs(self, record: RunRecord) -> None:
        req = record.request
        for key, value in self.input_resolver.resolve(req).items():
            setattr(req, key, value)
            record.artifacts[f"auto_detected_{key}"] = value

    def _normalize_request_metadata(self, record: RunRecord) -> bool:
        self.run_preparation_service.config = self.config
        return self.run_preparation_service.normalize_metadata(record)

    def _prepare_dad_guided_route(self, record: RunRecord) -> None:
        self.dad_service.prepare_guided_route(record)

    def _ensure_dad_chromatogram(self, record: RunRecord) -> bool:
        return self.dad_service.ensure_chromatogram(record)

    def _persist_analysis_preferences(self, record: RunRecord) -> None:
        self.dad_service.persist_preferences(record)

    def _pause_for_feature_detection_checkpoint(self, record: RunRecord) -> bool:
        return self.checkpoint_service.pause_feature_detection(record)


    def _ensure_checkpoint_feature_table(self, record: RunRecord) -> Path | None:
        return self.checkpoint_service.ensure_feature_table(record)


    def _pause_for_feature_ms2_linkage_checkpoint(self, record: RunRecord) -> bool:
        return self.checkpoint_service.pause_feature_ms2_linkage(record)


    def _pause_for_identity_evidence_checkpoint(self, record: RunRecord) -> bool:
        return self.checkpoint_service.pause_identity_evidence(record)


    def _complete_dad_guided_route_after_pipeline(self, record: RunRecord) -> str:
        return self.dad_service.complete_after_pipeline(record)

    def _resolve_dad_feature_table(self, pipeline_dir: Path) -> Path:
        return self.dad_service.resolve_feature_table(pipeline_dir)

    def _validate_environment(self, record: RunRecord) -> None:
        self.run_preparation_service.validate_environment(record)

    def _run_intake(self, record: RunRecord) -> None:
        self.run_preparation_service.run_intake(record)

    def _build_final_pipeline_command(self, record: RunRecord, out_dir: Path, *, stop_after: str = "") -> list[str]:
        return self.pipeline_service.build_command(record, out_dir, stop_after=stop_after)

    def _attach_private_literature_library(
        self,
        record: RunRecord,
        command: list[str],
        pipeline_out_dir: Path,
    ) -> dict[str, Any]:
        return self.private_literature_service.attach(record, command, pipeline_out_dir)

    def _run_final_pipeline(self, record: RunRecord) -> None:
        self.pipeline_service.run(record)

    def _prepare_route_knowledge_targets(self, record: RunRecord) -> str:
        return self.pipeline_service.prepare_route_targets(record)

    def _run_conversion_if_needed(self, record: RunRecord) -> None:
        self.conversion_service.run_if_needed(record)

    def _build_review_msp_from_mgf(self, record: RunRecord) -> None:
        self.conversion_service.build_review_msp(record)

    def _read_mgf_spectra(self, path: Path) -> list[dict[str, Any]]:
        return self.conversion_service.read_mgf_spectra(path)

    def _prepare_raw_for_conversion(self, record: RunRecord, conversion_dir: Path) -> Path:
        return self.conversion_service.prepare_raw(record, conversion_dir)

    def _run_demo(self, record: RunRecord) -> None:
        self.report_package_service.build_demo(
            record,
            self.run_dir(record.run_id),
            self.config.knowledge_base_dir,
        )

    def _collect_artifacts(self, record: RunRecord) -> None:
        self.report_package_service.collect(record)
        self._save(record)

    def _run_command(self, record: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
        return self.command_service.run(record, command, label)


    def _run_command_with_final_pipeline_progress(self, record: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
        return self.command_service.run_pipeline(record, command, label)


    def _poll_final_pipeline_progress(self, record: RunRecord, seen: set[str]) -> None:
        self.command_service.poll_pipeline_progress(record, seen)


    def _count_files_fast(self, directory: Path, pattern: str) -> int:
        return self.command_service.count_files_fast(directory, pattern)


    def _count_csv_rows_fast(self, path: Path) -> int:
        return self.command_service.count_csv_rows_fast(path)


    def _set_status(self, record: RunRecord, status: str, message: str) -> None:
        if status in {'running','complete'}:self.check_stop(record.run_id)
        self.run_repository.set_status(record, status, message)

    def set_run_status(self, record: RunRecord, status: str, message: str) -> None:
        self._set_status(record, status, message)

    def _save(self, record: RunRecord) -> None:
        self.run_repository.save(record)

    def save_record(self, record: RunRecord) -> None:
        self._save(record)

    def _event(self, record: RunRecord, step: str, status: str, message: str, extra: dict[str, Any] | None = None) -> None:
        self.run_repository.append_event(record, step, status, message, extra)

    def emit_event(self, record: RunRecord, step: str, status: str, message: str, extra: dict[str, Any] | None = None) -> None:
        self._event(record, step, status, message, extra)

    def run_command(self, record: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
        return self._run_command(record, command, label)

    def build_pipeline_command(self, record: RunRecord, out_dir: Path, *, stop_after: str = "") -> list[str]:
        return self.pipeline_service.build_command(record, out_dir, stop_after=stop_after)

    def run_pipeline_command(self, record: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
        return self._run_command_with_final_pipeline_progress(record, command, label)

    def import_pipeline_steps(self, record: RunRecord, manifest: dict[str, Any]) -> None:
        self._import_final_pipeline_steps(record, manifest)

    def _import_final_pipeline_steps(self, record: RunRecord, manifest: dict[str, Any]) -> None:
        self.pipeline_service.import_steps(record, manifest)


def copy_report_artifacts(run: RunRecord, target_dir: Path) -> dict[str, str]:
    """Compatibility wrapper for integrations that imported this helper."""
    return ReportPackageService.copy_artifacts(run, target_dir)
