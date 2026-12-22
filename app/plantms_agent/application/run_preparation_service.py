from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..config import AppConfig
from ..domain.run_record import RunRecord
from ..external_tools import build_environment_report
from ..intake_normalizer import normalize_with_ai, ALLOWED_PART_CODES
from ..maintenance import sanitize_text
from .runtime_port import WorkflowRuntime


METADATA_BLOCKERS = frozenset({
    "blocked_offline_metadata_needs_code", "blocked_ai_not_configured",
    "blocked_ai_metadata_normalization_failed", "blocked_ai_confirmation_required",
    "blocked_invalid_anthocyanin_state", "blocked_invalid_metadata_codes",
    "metadata_ready_to_continue",
})


class RunPreparationService:
    """Environment, metadata normalization, and strict sample intake."""

    def __init__(self, config: AppConfig, runtime: WorkflowRuntime) -> None:
        self.config = config
        self.runtime = runtime

    def validate_environment(self, record: RunRecord) -> None:
        if record.request.run_mode == "intake_only":
            required = [self.config.python_exe, self.config.scripts_dir / "run_lcmsms_analysis_agent.py", self.config.scripts_dir / "strict_entry_gate.py"]
            problems = ["missing:" + str(path) for path in required if not path.is_file()]
            record.artifacts["environment_report_status"] = "blocked" if problems else "pass_intake_only"
            if problems:
                record.blockers = problems
                self.runtime.set_run_status(record, "blocked", "入口检查组件缺失")
            return
        if record.request.analysis_profile == "group_ms_match":
            # Check only the selected local route; don't launch probes for
            # structure predictors, online services or vendor cross-checks.
            required = [self.config.python_exe, *[self.config.scripts_dir / name for name in ("run_lcmsms_analysis_agent.py", "run_group_ms_screening.py", "run_final_lcmsms_pipeline.py", "extract_openms_feature_table.py", "link_feature_table_to_mgf.py")]]
            problems = ["missing:" + str(path) for path in required if not path.is_file()]
            if "public" in set(record.request.ms_match_sources.split(",")):
                libraries = self.config.knowledge_base_dir / "spectral_libraries"
                if not libraries.is_dir() or not any(libraries.glob("*.mgf")):
                    problems.append("selected_public_ms_library:not_configured")
            if "literature" in set(record.request.ms_match_sources.split(",")) and not (self.config.skill_dir / "resources/literature_ms_evidence_v4/literature_ms_evidence.csv").is_file():
                problems.append("selected_literature_ms_library:not_configured")
            record.artifacts["environment_report_status"] = "blocked" if problems else "pass_selected_local_route"
            if problems:
                record.blockers = problems
                self.runtime.emit_event(record, "engine", "blocked", "所选本地筛查路线缺少必要组件", {"problems": problems})
                self.runtime.set_run_status(record, "blocked", "本地筛查组件缺失")
            return
        report = build_environment_report(self.config)
        record.artifacts["environment_report_status"] = report["overall_status"]
        record.artifacts["environment_edition"] = report["edition"]
        problems = self.config.validate()
        if report["overall_status"] != "pass":
            self.runtime.emit_event(
                record,
                "environment",
                "blocked",
                "Environment check has red items; only routes that do not require them may run",
                report,
            )
        if problems:
            record.blockers = problems
            self.runtime.emit_event(
                record,
                "engine",
                "blocked",
                "Backend engine configuration failed",
                {"problems": problems, "environment": report},
            )
            self.runtime.set_run_status(record, "blocked", "PlantMS engine is not configured")

    def normalize_metadata(self, record: RunRecord, *, force: bool = False) -> bool:
        req = record.request
        artifact = self.runtime.run_dir(record.run_id) / "metadata_normalization.json"
        # General MS screening does not depend on a botanical routing model.
        # Preserve human descriptions; an unknown state is not an absence claim.
        if req.analysis_profile == "group_ms_match":
            payload = {
                "schema_version": 1, "status": "complete_local_screening_metadata",
                "source": "user_declared_screening_only", "plant_code": req.plant,
                "plant_part_code": req.plant_part, "legacy_flower_state": req.flower_state,
                "anthocyanin_state": {"flower": "present", "nonflower": "absent"}.get(req.flower_state, "unknown"),
                "input_metadata": {"plant": req.plant, "plant_part": req.plant_part,
                                   "flower_state": req.flower_state, "polarity": req.polarity},
                "scientific_authority": "user_description_not_species_or_compound_confirmation",
                "ai_request_sent": False,
            }
            if not req.plant or not req.plant_part or req.flower_state not in {"flower", "nonflower", "unknown"}:
                raise ValueError("请填写植物与部位；花色苷未检测可明确选择未知。")
            self._write_metadata_artifact(record, artifact, payload)
            return True
        # Keep an accepted proposal's provenance when the user continues analysis.
        if not force and artifact.is_file():
            try:
                accepted = json.loads(artifact.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                accepted = {}
            if not isinstance(accepted, dict):
                accepted = {}
            if (accepted.get("status") in {"complete_local_metadata_normalization", "complete_user_confirmed_metadata_normalization", "complete_ai_metadata_normalization"}
                    and accepted.get("plant_code") == req.plant
                    and accepted.get("plant_part_code") == req.plant_part
                    and accepted.get("legacy_flower_state") == req.flower_state):
                return True
        original_input = {"plant": req.plant, "plant_part": req.plant_part,
                          "flower_state": req.flower_state, "polarity": req.polarity}
        unresolved = any(
            any(ord(char) > 127 for char in value)
            for value in (req.plant, req.plant_part, req.flower_state)
        )
        if unresolved and not req.metadata_ai_enabled:
            payload = {"schema_version": 1, "status": "blocked_offline_metadata_needs_code", "source": "local_only", "reason": "本步AI标准化未获许可。可在当前项目修改样品信息，或允许仅发送植物／部位文字后重试本步；后续联网补文献开关不作用于本步。", "scientific_authority": "metadata_routing_only", "input_metadata": original_input}
            self._write_metadata_artifact(record, artifact, payload)
            record.blockers = [payload["status"]]
            self.runtime.emit_event(record, "metadata_normalization", "needs_user", payload["reason"], payload)
            self.runtime.set_run_status(record, "needs_user", payload["reason"])
            return False
        if not unresolved:
            anthocyanin_state = {"flower": "present", "nonflower": "absent"}.get(
                req.flower_state, ""
            )
            payload = {
                "schema_version": 1,
                "status": (
                    "complete_local_metadata_normalization"
                    if anthocyanin_state
                    else "blocked_invalid_anthocyanin_state"
                ),
                "source": "local_alias_or_ascii_input",
                "plant_code": req.plant,
                "plant_part_code": req.plant_part,
                "anthocyanin_state": anthocyanin_state,
                "legacy_flower_state": req.flower_state,
                "confidence": 1.0,
                "scientific_authority": "metadata_routing_only",
            }
            if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", req.plant) or req.plant_part not in ALLOWED_PART_CODES:
                payload.update(status="blocked_invalid_metadata_codes", reason="植物代码须为小写英文／数字／下划线，部位须为允许的代码；可修改后重试本步。")
            if str(payload["status"]).startswith("blocked_"):
                payload["input_metadata"] = original_input
                self._write_metadata_artifact(record, artifact, payload)
                record.blockers = [str(payload["status"])]
                self.runtime.set_run_status(record, "needs_user", str(payload.get("reason") or "请明确花青素状态后重试本步。"))
                return False
        else:
            try:
                payload = normalize_with_ai(
                    self.config,
                    req.plant,
                    req.plant_part,
                    req.flower_state,
                    req.polarity,
                ).to_dict()
            except Exception as exc:  # Fail closed before raw processing.
                payload = {
                    "schema_version": 1,
                    "status": "blocked_ai_metadata_normalization_failed",
                    "source": "ai",
                    "confidence": 0.0,
                    "reason": sanitize_text(str(exc), self.config)[:300],
                    "scientific_authority": "metadata_routing_only",
                }
            # Naming proposals never silently become sample facts, on either route.
            if payload.get("status") == "complete_ai_metadata_normalization":
                payload["status"] = "blocked_ai_confirmation_required"
                payload["reason"] = str(payload.get("reason") or "") + "；请核对植物代码与部位后确认，这不是物种或成分鉴定。"
            payload["input_metadata"] = original_input
            if payload.get("status") == "complete_ai_metadata_normalization":
                req.plant = str(payload["plant_code"])
                req.plant_part = str(payload["plant_part_code"])
                req.flower_state = str(payload["legacy_flower_state"])
            else:
                self._write_metadata_artifact(record, artifact, payload)
                record.blockers = [
                    str(payload.get("status") or "blocked_ai_metadata_normalization_failed")
                ]
                self.runtime.emit_event(
                    record,
                    "metadata_normalization",
                    "needs_user",
                    str(payload.get("reason") or "Sample metadata requires user confirmation"),
                    payload,
                )
                self.runtime.set_run_status(
                    record,
                    "needs_user",
                    "Sample metadata could not be normalized with high confidence",
                )
                return False
        payload["input_metadata"] = original_input
        self._write_metadata_artifact(record, artifact, payload)
        self.runtime.emit_event(
            record,
            "metadata_normalization",
            "complete",
            "Sample metadata normalized before strict intake",
            payload,
        )
        self.runtime.save_record(record)
        return True

    def confirm_metadata(self, record: RunRecord) -> None:
        if record.status != "needs_user" or "blocked_ai_confirmation_required" not in record.blockers:
            raise ValueError("run_is_not_waiting_for_metadata_confirmation")
        artifact_text = str(record.artifacts.get("metadata_normalization", "") or "")
        artifact = (
            Path(artifact_text)
            if artifact_text
            else self.runtime.run_dir(record.run_id) / "metadata_normalization.json"
        )
        try:
            payload = json.loads(artifact.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("metadata_normalization_artifact_missing_or_invalid") from exc
        if not isinstance(payload, dict):
            raise ValueError("metadata_normalization_artifact_missing_or_invalid")

        plant_code = str(payload.get("plant_code") or "").strip()
        plant_part_code = str(payload.get("plant_part_code") or "").strip()
        anthocyanin_state = str(payload.get("anthocyanin_state") or "").strip().lower()
        flower_state = {"present": "flower", "absent": "nonflower"}.get(anthocyanin_state, "")
        if (not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", plant_code)
                or plant_part_code not in ALLOWED_PART_CODES or not flower_state):
            raise ValueError("metadata_normalization_proposal_is_incomplete")
        if record.request.flower_state in {"flower", "nonflower"} and record.request.flower_state != flower_state:
            raise ValueError("metadata_normalization_proposal_contradicts_user_anthocyanin_state")

        record.request.plant = plant_code
        record.request.plant_part = plant_part_code
        record.request.flower_state = flower_state
        payload.update(
            {
                "status": "complete_user_confirmed_metadata_normalization",
                "user_confirmed": True,
                "confirmed_at": time.time(),
                "legacy_flower_state": flower_state,
            }
        )
        self._write_metadata_artifact(record, artifact, payload)
        record.blockers = [
            item for item in record.blockers if item != "blocked_ai_confirmation_required"
        ]
        self.runtime.emit_event(
            record,
            "metadata_normalization",
            "complete",
            "User accepted the proposed routing metadata",
            {
                "plant_code": plant_code,
                "plant_part_code": plant_part_code,
                "anthocyanin_state": anthocyanin_state,
                "user_confirmed": True,
            },
        )
        self.runtime.set_run_status(record, "running", "Metadata confirmed; resuming analysis")

    def run_intake(self, record: RunRecord) -> None:
        req = record.request
        analysis_dir = Path(req.analysis_dir)
        command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "run_lcmsms_analysis_agent.py"),
            "--raw-file",
            req.raw_file,
            "--raw-scan-file",
            req.raw_scan_file,
            "--plant",
            req.plant,
            "--plant-part",
            req.plant_part,
            "--flower-state",
            req.flower_state,
            "--polarity",
            req.polarity,
            "--out-dir",
            str(analysis_dir),
        ]
        if req.analysis_profile == "group_ms_match":
            command.extend(["--analysis-profile", "group_ms_match"])
        result = self.runtime.run_command(record, command, "intake_agent")
        state_path = analysis_dir / "lcmsms_agent_state.json"
        gate_path = analysis_dir / "00_strict_entry_gate" / "strict_entry_gate_manifest.json"
        record.artifacts["lcmsms_agent_state"] = str(state_path)
        record.artifacts["strict_entry_gate_manifest"] = str(gate_path)
        if result.returncode != 0:
            record.blockers.append("intake_agent_failed_or_blocked")
            self.runtime.emit_event(
                record,
                "intake_agent",
                "blocked",
                "Sample intake did not pass",
                {"returncode": result.returncode},
            )
            self.runtime.set_run_status(record, "blocked", "Sample intake did not pass")
            return
        if not state_path.exists() or not gate_path.exists():
            record.blockers.append("intake_artifact_missing")
            self.runtime.emit_event(
                record, "intake_agent", "blocked", "Expected intake artifacts are missing"
            )
            self.runtime.set_run_status(record, "blocked", "Sample intake artifacts are missing")
            return
        self.runtime.emit_event(
            record,
            "intake_agent",
            "complete",
            "Strict entry gate passed",
            {"state": str(state_path), "manifest": str(gate_path)},
        )

    @staticmethod
    def _write_metadata_artifact(
        record: RunRecord, artifact: Path, payload: dict[str, object]
    ) -> None:
        artifact.parent.mkdir(parents=True, exist_ok=True)
        if artifact.exists():
            history = artifact.parent / "metadata_history"
            history.mkdir(exist_ok=True)
            (history / f"metadata_{time.time_ns()}.json").write_bytes(artifact.read_bytes())
        temporary = artifact.with_name(artifact.name + ".tmp")
        try:
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(artifact)
        finally:
            temporary.unlink(missing_ok=True)
        record.artifacts["metadata_normalization"] = str(artifact)
