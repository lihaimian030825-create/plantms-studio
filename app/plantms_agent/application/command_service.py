from __future__ import annotations

import json
import csv
import subprocess
import time
from pathlib import Path
from typing import Any

from ..domain.run_record import RunRecord
from ..infrastructure.process_executor import ProcessExecutor
from .runtime_port import WorkflowRuntime


class CommandService:
    """Logged worker execution and final-pipeline progress monitoring."""

    def __init__(self, runtime: WorkflowRuntime, executor: ProcessExecutor) -> None:
        self.runtime = runtime
        self.executor = executor

    def run(self, record: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
        self._check_stop(record)
        run_dir = self.runtime.run_dir(record.run_id)
        log_path = run_dir / f"{label}.log"
        record.commands.append(command)
        self.runtime.emit_event(record, label, "running", "Command started", {"command": command, "log": str(log_path)})
        self.runtime.save_record(record)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        last_event = started
        with log_path.open("w", encoding="utf-8", errors="replace") as log_handle:
            log_handle.write("COMMAND:\n" + " ".join(command) + "\n\nSTDOUT_STDERR:\n")
            log_handle.flush()
            def on_tick(elapsed: float) -> None:
                self._check_stop(record)
                nonlocal last_event
                now = time.monotonic()
                if now - last_event >= 3.0:
                    last_event = now
                    log_handle.flush()
                    self.runtime.emit_event(
                        record,
                        label,
                        "running",
                        "Command still running",
                        {
                            "log": str(log_path),
                            "elapsed_seconds": round(now - started, 1),
                            "log_size_bytes": log_path.stat().st_size if log_path.exists() else 0,
                        },
                    )
            returncode = self.executor.run(command, log_handle, on_tick=on_tick)
        self._check_stop(record)
        record.artifacts[f"{label}_log"] = str(log_path)
        step_status = "complete" if returncode == 0 else "failed"
        self.runtime.emit_event(record, label, step_status, "Command finished", {"returncode": returncode, "log": str(log_path)})
        self.runtime.save_record(record)
        return subprocess.CompletedProcess(command, returncode, "", "")

    def run_pipeline(
        self,
        record: RunRecord,
        command: list[str],
        label: str,
    ) -> subprocess.CompletedProcess[str]:
        self._check_stop(record)
        run_dir = self.runtime.run_dir(record.run_id)
        log_path = run_dir / f"{label}.log"
        record.commands.append(command)
        self.runtime.emit_event(record, label, "running", "Command started", {"command": command, "log": str(log_path)})
        self.runtime.save_record(record)

        seen: set[str] = set()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8", errors="replace") as log_handle:
            log_handle.write("COMMAND:\n" + " ".join(command) + "\n\nSTDOUT_STDERR:\n")
            log_handle.flush()
            def on_tick(_elapsed: float) -> None:
                self._check_stop(record)
                self.poll_pipeline_progress(record, seen)
            returncode = self.executor.run(command, log_handle, poll_seconds=3.0, on_tick=on_tick)
        self._check_stop(record)
        self.poll_pipeline_progress(record, seen)
        record.artifacts[f"{label}_log"] = str(log_path)
        step_status = "complete" if returncode == 0 else "failed"
        self.runtime.emit_event(record, label, step_status, "Command finished", {"returncode": returncode, "log": str(log_path)})
        self.runtime.save_record(record)
        return subprocess.CompletedProcess(command, returncode, "", "")

    def _check_stop(self,record):
        check=getattr(self.runtime,'check_stop',None)
        if check is not None:check(record.run_id)

    def poll_pipeline_progress(self, record: RunRecord, seen: set[str]) -> None:
        analysis_dir = Path(record.request.analysis_dir)
        if getattr(record.request, "analysis_profile", "full_evidence") == "group_ms_match":
            path = analysis_dir / "group_ms_pipeline_v1/group_progress.json"
            try:
                progress = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if not isinstance(progress, dict):
                return
            if progress.get("execution_id") != record.artifacts.get("group_execution_id"):
                return
            key = json.dumps([progress.get("stage"), progress.get("status"), progress.get("message")], ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                self.runtime.emit_event(record, "group_ms_screening", str(progress.get("status", "running")), str(progress.get("message", "本地 MS 筛查")), progress)
            return
        root = analysis_dir / "final_pipeline_v1"
        if not root.exists():
            return

        milestones = [
            ("00_auto_raw_feature_universe/mgf_all_features.csv", "feature", "MS2 原始候选宇宙已建立"),
            ("00_independent_full_raw_target_rescue/target_backsearch_audit.csv", "feature", "路线/知识库目标已回搜"),
            ("01_feature_first_fresh_screening/feature_first_fresh_initial_screening_candidates.csv", "feature", "feature-first 候选初筛已生成"),
            ("01a_feature_mgf_ms2_link_audit/feature_mgf_ms2_link_audit.csv", "ms2", "MS1-MS2 同峰链接审计已生成"),
            ("01c_targeted_eic_peak_evidence/merged_feature_peak_evidence/feature_peak_evidence_audit.csv", "peak", "EIC 峰真实性证据已合并"),
            ("02_candidate_to_feature_same_peak/candidate_to_feature_ms1_ms2_same_peak_audit.csv", "ms2", "候选到特征同峰审计已完成"),
            ("03_isotope_adduct_grouping/isotope_adduct_feature_groups.csv", "feature", "同位素/加合物分组已完成"),
            ("04_strict_same_peak_refinement/strict_same_peak_70_refined_manuscript_readiness.csv", "identity", "严格同峰候选精修已完成"),
            ("05_paper_gap_audit/paper_gap_audit.csv", "gate", "论文证据缺口审计已完成"),
            ("06_blank_qc_main_table_gate/final_master_blank_qc_gated.csv", "gate", "blank/QC 主表闸门已完成"),
            ("06b_human_like_candidate_review/human_like_reviewed_master.csv", "gate", "真人式候选复核表已生成"),
            ("08_final_reporting_tables/supplementary_review.csv", "report", "最终补充复核表已生成"),
            ("09_final_table_image/final_reporting_table.png", "report", "论文式 Table 1 图片已生成"),
            ("99_postflight_strict_landing_audits/workflow_gate_manifest/workflow_gate_manifest_summary.json", "gate", "workflow gate postflight 已完成"),
            ("final_pipeline_manifest.json", "report", "final manifest 已写出"),
        ]
        for rel_path, step, message in milestones:
            key = f"file:{rel_path}"
            path = root / rel_path
            if key not in seen and path.exists() and path.stat().st_size > 0:
                seen.add(key)
                extra: dict[str, Any] = {"artifact": str(path)}
                if path.suffix.lower() == ".csv":
                    extra["rows"] = self.count_csv_rows_fast(path)
                self.runtime.emit_event(record, step, "complete", message, extra)

        eic_dir = root / "01c_targeted_eic_peak_evidence" / "eic_images_and_audit" / "eic_images"
        if eic_dir.exists():
            count = self.count_files_fast(eic_dir, "*.png")
            candidate_total = self.count_csv_rows_fast(
                root / "01_feature_first_fresh_screening" / "feature_first_fresh_initial_screening_candidates.csv"
            )
            thresholds = sorted({value for value in [1, 100, 250, 500, 750, 1000, 1250, candidate_total] if value > 0})
            for threshold in thresholds:
                key = f"eic:{threshold}"
                if count >= threshold and key not in seen:
                    seen.add(key)
                    complete = candidate_total > 0 and count >= candidate_total
                    self.runtime.emit_event(
                        record,
                        "peak",
                        "complete" if complete else "running",
                        f"EIC 峰图进度 {count}/{candidate_total or '?'}",
                        {
                            "eic_images_written": count,
                            "eic_images_expected": candidate_total,
                            "eic_images_dir": str(eic_dir),
                        },
                    )

        cards_dir = root / "06b_human_like_candidate_review" / "candidate_cards"
        if cards_dir.exists():
            count = self.count_files_fast(cards_dir, "*.md")
            candidate_total = self.count_csv_rows_fast(
                root / "06b_human_like_candidate_review" / "human_like_candidate_decisions.csv"
            )
            thresholds = sorted({value for value in [1, 100, 250, 500, 750, 1000, 1250, candidate_total] if value > 0})
            for threshold in thresholds:
                key = f"cards:{threshold}"
                if count >= threshold and key not in seen:
                    seen.add(key)
                    complete = candidate_total > 0 and count >= candidate_total
                    self.runtime.emit_event(
                        record,
                        "gate",
                        "complete" if complete else "running",
                        f"候选复核卡进度 {count}/{candidate_total or '?'}",
                        {
                            "candidate_cards_written": count,
                            "candidate_cards_expected": candidate_total,
                            "candidate_cards_dir": str(cards_dir),
                        },
                    )

        progress_json = (
            root
            / "99_postflight_strict_landing_audits"
            / "route_controllers"
            / "peakview"
            / "peakview_route_control"
            / "fast_route"
            / "peakview_fast_route_progress.json"
        )
        if progress_json.exists():
            try:
                progress = json.loads(progress_json.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                progress = {}
            stage = str(progress.get("stage", "")).strip()
            key = f"peakview_progress:{stage}"
            if stage and key not in seen:
                seen.add(key)
                self.runtime.emit_event(record, "peak", "running", f"PeakView/vendor route: {stage}", progress)

    def count_files_fast(self, directory: Path, pattern: str) -> int:
        try:
            return sum(1 for _path in directory.glob(pattern))
        except OSError:
            return 0

    def count_csv_rows_fast(self, path: Path) -> int:
        try:
            with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
                reader = csv.reader(handle)
                next(reader, None)
                return sum(1 for row in reader if row)
        except (OSError, csv.Error):
            return 0
