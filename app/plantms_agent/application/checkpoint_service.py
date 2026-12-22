from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..dad_guided_search import split_values
from ..domain.run_record import RunRecord
from .runtime_port import WorkflowRuntime


class CheckpointService:
    """Execute review checkpoints without owning top-level run orchestration."""

    def __init__(self, config: AppConfig, runtime: WorkflowRuntime) -> None:
        self.config = config
        self.runtime = runtime

    def pause_feature_detection(self, record: RunRecord) -> bool:
        req = record.request
        selected = set(split_values(req.review_checkpoints))
        approved = set(split_values(req.approved_checkpoints))
        if "feature_detection" not in selected or "feature_detection" in approved:
            return False
        if not req.mzml or not Path(req.mzml).is_file():
            record.blockers.append("feature_detection_checkpoint:missing_mzml")
            self.runtime.emit_event(record, "feature_detection_checkpoint", "blocked", "Checkpoint requires a current mzML file")
            self.runtime.set_run_status(record, "blocked", "Feature-detection checkpoint cannot run without mzML")
            return True

        revision = max(0, req.feature_detection_checkpoint_revision)
        out_dir = Path(req.analysis_dir) / "checkpoints" / "feature_detection" / f"revision_{revision:02d}"
        supplied_feature_table = Path(req.ms_feature_table) if req.ms_feature_table and Path(req.ms_feature_table).is_file() else None
        feature_table = supplied_feature_table or out_dir / "openms" / "openms_features_standard.csv"
        manifest = (
            out_dir / "provided_feature_table_manifest.json"
            if supplied_feature_table
            else out_dir / "openms" / "openms_feature_detection_manifest.json"
        )
        overview = out_dir / "review" / "feature_detection_overview.png"
        review_queue = out_dir / "review" / "feature_detection_review_queue.csv"
        summary_path = out_dir / "review" / "feature_detection_checkpoint_summary.json"

        preflight_dir = out_dir / "preflight"
        preflight_manifest = preflight_dir / "analysis_toolchain_preflight.json"
        if not preflight_manifest.is_file():
            preflight_command = [
                str(self.config.python_exe),
                str(self.config.scripts_dir / "preflight_analysis_toolchain.py"),
                "--tools-dir",
                str(self.config.tools_dir),
                "--out-dir",
                str(preflight_dir),
                "--mzml",
                req.mzml,
            ]
            if req.mgf:
                preflight_command.extend(["--mgf", req.mgf])
            if supplied_feature_table:
                preflight_command.extend(["--feature-table", str(supplied_feature_table)])
            result = self.runtime.run_command(record, preflight_command, f"feature_detection_preflight_r{revision:02d}")
            if result.returncode != 0 or not preflight_manifest.is_file():
                record.blockers.append("feature_detection_checkpoint_preflight_failed")
                self.runtime.emit_event(record, "feature_detection_checkpoint", "failed", "Feature-detection preflight did not land")
                self.runtime.set_run_status(record, "failed", "Feature-detection checkpoint preflight failed")
                return True

        if supplied_feature_table and not manifest.is_file():
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(
                json.dumps(
                    {
                        "status": "complete_supplied_feature_table_checkpoint_input",
                        "feature_table": str(supplied_feature_table),
                        "revision": revision,
                    },
                    ensure_ascii=True,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        elif not feature_table.is_file() or not manifest.is_file():
            command = [
                str(self.config.python_exe),
                str(self.config.scripts_dir / "extract_openms_feature_table.py"),
                "--mzml",
                req.mzml,
                "--out-dir",
                str(out_dir / "openms"),
            ]
            if req.feature_detection_noise_threshold:
                command.extend(["--noise-threshold-int", req.feature_detection_noise_threshold])
            self.runtime.emit_event(
                record,
                "feature_detection_checkpoint",
                "running",
                "Detect chromatographic features before the review checkpoint",
                {"revision": revision, "noise_threshold": req.feature_detection_noise_threshold or "auto"},
            )
            result = self.runtime.run_command(record, command, f"feature_detection_checkpoint_r{revision:02d}")
            if result.returncode != 0 or not feature_table.is_file():
                record.blockers.append("feature_detection_checkpoint_failed")
                self.runtime.emit_event(record, "feature_detection_checkpoint", "failed", "Feature detection did not write a usable table")
                self.runtime.set_run_status(record, "failed", "Feature-detection checkpoint failed")
                return True

        overview_command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "build_feature_detection_overview.py"),
            "--feature-table",
            str(feature_table),
            "--out-dir",
            str(out_dir / "review"),
        ]
        result = self.runtime.run_command(record, overview_command, f"feature_detection_overview_r{revision:02d}")
        if result.returncode != 0 or not overview.is_file() or not review_queue.is_file():
            record.blockers.append("feature_detection_checkpoint_overview_failed")
            self.runtime.emit_event(record, "feature_detection_checkpoint", "failed", "Checkpoint overview did not land")
            self.runtime.set_run_status(record, "failed", "Feature-detection overview failed")
            return True

        record.artifacts.update(
            {
                "active_review_checkpoint": "feature_detection",
                "feature_detection_checkpoint_feature_table": str(feature_table),
                "feature_detection_checkpoint_manifest": str(manifest),
                "feature_detection_checkpoint_preflight": str(preflight_manifest),
                "feature_detection_checkpoint_overview": str(overview),
                "feature_detection_checkpoint_review_queue": str(review_queue),
                "feature_detection_checkpoint_summary": str(summary_path),
            }
        )
        summary: dict[str, Any] = {}
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        self.runtime.emit_event(
            record,
            "feature_detection_checkpoint",
            "paused_review",
            "Feature detection is paused for interval and peak-shape review",
            summary,
        )
        self.runtime.set_run_status(record, "paused_review", "Waiting for feature-detection checkpoint approval")
        return True

    def ensure_feature_table(self, record: RunRecord) -> Path | None:
        req = record.request
        supplied = Path(req.ms_feature_table) if req.ms_feature_table and Path(req.ms_feature_table).is_file() else None
        if supplied:
            return supplied
        shared_dir = Path(req.analysis_dir) / "checkpoints" / "_shared_feature_detection"
        feature_table = shared_dir / "openms_features_standard.csv"
        manifest = shared_dir / "openms_feature_detection_manifest.json"
        if feature_table.is_file() and manifest.is_file():
            req.ms_feature_table = str(feature_table)
            return feature_table
        if not req.mzml or not Path(req.mzml).is_file():
            return None
        command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "extract_openms_feature_table.py"),
            "--mzml",
            req.mzml,
            "--out-dir",
            str(shared_dir),
        ]
        if req.feature_detection_noise_threshold:
            command.extend(["--noise-threshold-int", req.feature_detection_noise_threshold])
        result = self.runtime.run_command(record, command, "checkpoint_shared_feature_detection")
        if result.returncode != 0 or not feature_table.is_file() or not manifest.is_file():
            return None
        req.ms_feature_table = str(feature_table)
        record.artifacts["checkpoint_shared_feature_table"] = str(feature_table)
        record.artifacts["checkpoint_shared_feature_manifest"] = str(manifest)
        return feature_table

    def pause_feature_ms2_linkage(self, record: RunRecord) -> bool:
        req = record.request
        selected = set(split_values(req.review_checkpoints))
        approved = set(split_values(req.approved_checkpoints))
        if "feature_ms2_linkage" not in selected or "feature_ms2_linkage" in approved:
            return False
        feature_table = self.ensure_feature_table(record)
        if feature_table is None or not req.mgf or not Path(req.mgf).is_file():
            record.blockers.append("feature_ms2_linkage_checkpoint:missing_feature_table_or_mgf")
            self.runtime.emit_event(
                record,
                "feature_ms2_linkage_checkpoint",
                "blocked",
                "MS1-MS2 linkage checkpoint requires an accepted feature table and current MGF",
            )
            self.runtime.set_run_status(record, "blocked", "MS1-MS2 linkage checkpoint input is missing")
            return True

        revision = max(0, req.feature_ms2_linkage_checkpoint_revision)
        out_dir = Path(req.analysis_dir) / "checkpoints" / "feature_ms2_linkage" / f"revision_{revision:02d}"
        link_dir = out_dir / "linkage"
        review_dir = out_dir / "review"
        link_audit = link_dir / "feature_mgf_ms2_link_audit.csv"
        link_summary = link_dir / "feature_mgf_ms2_link_summary.json"
        overview = review_dir / "ms1_ms2_linkage_overview.png"
        review_queue = review_dir / "ms1_ms2_linkage_review_queue.csv"
        summary_path = review_dir / "ms1_ms2_linkage_checkpoint_summary.json"

        if not link_audit.is_file():
            command = [
                str(self.config.python_exe),
                str(self.config.scripts_dir / "link_feature_table_to_mgf.py"),
                "--feature-table",
                str(feature_table),
                "--mgf",
                req.mgf,
                "--out-dir",
                str(link_dir),
                "--ppm-tolerance",
                req.feature_ms2_linkage_ppm_tolerance,
                "--mz-abs-tolerance",
                "0.01",
                "--rt-tolerance-min",
                req.feature_ms2_linkage_rt_tolerance_min,
                "--min-fragments",
                "3",
            ]
            self.runtime.emit_event(
                record,
                "feature_ms2_linkage_checkpoint",
                "running",
                "Link MS2 scans to accepted chromatographic peak boundaries",
                {
                    "revision": revision,
                    "ppm_tolerance": req.feature_ms2_linkage_ppm_tolerance,
                    "rt_tolerance_min": req.feature_ms2_linkage_rt_tolerance_min,
                },
            )
            result = self.runtime.run_command(record, command, f"feature_ms2_linkage_checkpoint_r{revision:02d}")
            if result.returncode != 0 or not link_audit.is_file():
                record.blockers.append("feature_ms2_linkage_checkpoint_failed")
                self.runtime.set_run_status(record, "failed", "MS1-MS2 linkage checkpoint failed")
                return True

        overview_command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "build_ms1_ms2_linkage_overview.py"),
            "--link-audit",
            str(link_audit),
            "--out-dir",
            str(review_dir),
        ]
        result = self.runtime.run_command(record, overview_command, f"feature_ms2_linkage_overview_r{revision:02d}")
        if result.returncode != 0 or not overview.is_file() or not review_queue.is_file() or not summary_path.is_file():
            record.blockers.append("feature_ms2_linkage_checkpoint_overview_failed")
            self.runtime.set_run_status(record, "failed", "MS1-MS2 linkage overview failed")
            return True

        record.artifacts.update(
            {
                "active_review_checkpoint": "feature_ms2_linkage",
                "feature_ms2_linkage_checkpoint_feature_table": str(feature_table),
                "feature_ms2_linkage_checkpoint_link_audit": str(link_audit),
                "feature_ms2_linkage_checkpoint_link_summary": str(link_summary),
                "feature_ms2_linkage_checkpoint_overview": str(overview),
                "feature_ms2_linkage_checkpoint_review_queue": str(review_queue),
                "feature_ms2_linkage_checkpoint_summary": str(summary_path),
            }
        )
        summary: dict[str, Any] = {}
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        self.runtime.emit_event(
            record,
            "feature_ms2_linkage_checkpoint",
            "paused_review",
            "MS1-MS2 linkage is paused for ambiguous, weak, and missing-link review",
            summary,
        )
        self.runtime.set_run_status(record, "paused_review", "Waiting for MS1-MS2 linkage checkpoint approval")
        return True

    def pause_identity_evidence(self, record: RunRecord) -> bool:
        req = record.request
        selected = set(split_values(req.review_checkpoints))
        approved = set(split_values(req.approved_checkpoints))
        if "identity_evidence" not in selected or "identity_evidence" in approved:
            return False
        revision = max(0, req.identity_evidence_checkpoint_revision)
        out_dir = Path(req.analysis_dir) / "checkpoints" / "identity_evidence" / f"revision_{revision:02d}"
        pipeline_dir = out_dir / "pipeline"
        review_dir = out_dir / "review"
        checkpoint_manifest = pipeline_dir / "identity_evidence_checkpoint_manifest.json"
        evidence_table = pipeline_dir / "04a2_substance_reference_evidence" / "substance_reference_evidence.csv"
        overview = review_dir / "identity_evidence_overview.png"
        review_queue = review_dir / "identity_evidence_review_queue.csv"
        summary_path = review_dir / "identity_evidence_checkpoint_summary.json"

        if not checkpoint_manifest.is_file() or not evidence_table.is_file():
            command = self.runtime.build_pipeline_command(record, pipeline_dir, stop_after="identity_evidence")
            self.runtime.emit_event(
                record,
                "identity_evidence_checkpoint",
                "running",
                "Build library, PubChem, literature, and conservative candidate evidence before scientific gates",
                {"revision": revision},
            )
            result = self.runtime.run_pipeline_command(
                record, command, f"identity_evidence_checkpoint_r{revision:02d}"
            )
            if result.returncode != 0 or not checkpoint_manifest.is_file() or not evidence_table.is_file():
                record.blockers.append("identity_evidence_checkpoint_failed")
                self.runtime.set_run_status(record, "failed", "Identity-evidence checkpoint failed")
                return True

        overview_command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "build_identity_evidence_overview.py"),
            "--identity-evidence",
            str(evidence_table),
            "--out-dir",
            str(review_dir),
        ]
        result = self.runtime.run_command(record, overview_command, f"identity_evidence_overview_r{revision:02d}")
        if result.returncode != 0 or not overview.is_file() or not review_queue.is_file() or not summary_path.is_file():
            record.blockers.append("identity_evidence_checkpoint_overview_failed")
            self.runtime.set_run_status(record, "failed", "Identity-evidence overview failed")
            return True

        record.artifacts.update(
            {
                "active_review_checkpoint": "identity_evidence",
                "identity_evidence_checkpoint_manifest": str(checkpoint_manifest),
                "identity_evidence_checkpoint_table": str(evidence_table),
                "identity_evidence_checkpoint_overview": str(overview),
                "identity_evidence_checkpoint_review_queue": str(review_queue),
                "identity_evidence_checkpoint_summary": str(summary_path),
            }
        )
        summary: dict[str, Any] = {}
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        self.runtime.emit_event(
            record,
            "identity_evidence_checkpoint",
            "paused_review",
            "Identity/reference evidence is paused before deterministic scientific promotion gates",
            summary,
        )
        self.runtime.set_run_status(record, "paused_review", "Waiting for identity-evidence checkpoint approval")
        return True
