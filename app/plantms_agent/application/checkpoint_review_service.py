from __future__ import annotations

import json
from pathlib import Path

from ..dad_guided_search import split_values
from ..domain.run_record import RunRecord
from .runtime_port import WorkflowRuntime


class CheckpointReviewService:
    """Apply user review decisions to persisted checkpoint artifacts."""

    def __init__(self, runtime: WorkflowRuntime) -> None:
        self.runtime = runtime

    def apply_feature_detection(
        self, record: RunRecord, action: str, *, noise_threshold: str = ""
    ) -> None:
        if record.status != "paused_review":
            raise ValueError("run_is_not_paused_at_feature_detection_checkpoint")
        self._validate_action(action, {"continue", "rerun"})
        approved = set(split_values(record.request.approved_checkpoints))
        feature_table = str(
            record.artifacts.get("feature_detection_checkpoint_feature_table") or ""
        )
        if action == "continue":
            if not feature_table or not Path(feature_table).is_file():
                raise ValueError("feature_detection_checkpoint_artifact_missing")
            approved.add("feature_detection")
            record.request.ms_feature_table = feature_table
            message = "Feature-detection checkpoint approved; continue with MS1-MS2 linkage"
        else:
            threshold = str(noise_threshold or "").strip()
            if threshold:
                self._positive_number(threshold, "noise_threshold")
            approved.discard("feature_detection")
            record.request.feature_detection_noise_threshold = threshold
            record.request.feature_detection_checkpoint_revision += 1
            if record.request.ms_feature_table == feature_table:
                record.request.ms_feature_table = ""
            message = "Feature-detection checkpoint scheduled for parameterized rerun"
        record.request.approved_checkpoints = ",".join(sorted(approved))
        self._finish_review(
            record,
            "feature_detection_checkpoint",
            message,
            {
                "action": action,
                "noise_threshold": record.request.feature_detection_noise_threshold,
                "revision": record.request.feature_detection_checkpoint_revision,
            },
        )

    def apply_feature_ms2_linkage(
        self,
        record: RunRecord,
        action: str,
        *,
        ppm_tolerance: str = "",
        rt_tolerance_min: str = "",
    ) -> None:
        if (
            record.status != "paused_review"
            or record.artifacts.get("active_review_checkpoint") != "feature_ms2_linkage"
        ):
            raise ValueError("run_is_not_paused_at_feature_ms2_linkage_checkpoint")
        self._validate_action(action, {"continue", "rerun"})
        approved = set(split_values(record.request.approved_checkpoints))
        link_audit = str(
            record.artifacts.get("feature_ms2_linkage_checkpoint_link_audit") or ""
        )
        if action == "continue":
            if not link_audit or not Path(link_audit).is_file():
                raise ValueError("feature_ms2_linkage_checkpoint_artifact_missing")
            approved.add("feature_ms2_linkage")
            record.request.feature_ms2_link_audit = link_audit
            message = "MS1-MS2 linkage checkpoint approved; continue to identity evidence"
        else:
            ppm = str(
                ppm_tolerance or record.request.feature_ms2_linkage_ppm_tolerance
            ).strip()
            rt = str(
                rt_tolerance_min or record.request.feature_ms2_linkage_rt_tolerance_min
            ).strip()
            self._positive_number(ppm, "ppm_tolerance")
            self._positive_number(rt, "rt_tolerance_min")
            approved.discard("feature_ms2_linkage")
            record.request.feature_ms2_linkage_ppm_tolerance = ppm
            record.request.feature_ms2_linkage_rt_tolerance_min = rt
            record.request.feature_ms2_linkage_checkpoint_revision += 1
            if record.request.feature_ms2_link_audit == link_audit:
                record.request.feature_ms2_link_audit = ""
            message = "MS1-MS2 linkage checkpoint scheduled for parameterized rerun"
        record.request.approved_checkpoints = ",".join(sorted(approved))
        self._finish_review(
            record,
            "feature_ms2_linkage_checkpoint",
            message,
            {
                "action": action,
                "ppm_tolerance": record.request.feature_ms2_linkage_ppm_tolerance,
                "rt_tolerance_min": record.request.feature_ms2_linkage_rt_tolerance_min,
                "revision": record.request.feature_ms2_linkage_checkpoint_revision,
            },
        )

    def apply_identity_evidence(self, record: RunRecord, action: str = "continue") -> None:
        if (
            record.status != "paused_review"
            or record.artifacts.get("active_review_checkpoint") != "identity_evidence"
        ):
            raise ValueError("run_is_not_paused_at_identity_evidence_checkpoint")
        self._validate_action(action, {"continue"})
        evidence = str(record.artifacts.get("identity_evidence_checkpoint_table") or "")
        if not evidence or not Path(evidence).is_file():
            raise ValueError("identity_evidence_checkpoint_artifact_missing")
        approved = set(split_values(record.request.approved_checkpoints))
        approved.add("identity_evidence")
        record.request.approved_checkpoints = ",".join(sorted(approved))
        self._restore_identity_inputs(record)
        self._finish_review(
            record,
            "identity_evidence_checkpoint",
            "Identity-evidence checkpoint approved; continue to deterministic scientific gates",
            {"action": action},
        )

    def _restore_identity_inputs(self, record: RunRecord) -> None:
        manifest_text = str(
            record.artifacts.get("identity_evidence_checkpoint_manifest") or ""
        )
        if not manifest_text or not Path(manifest_text).is_file():
            return
        try:
            manifest = json.loads(Path(manifest_text).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        outputs = manifest.get("outputs", {}) if isinstance(manifest, dict) else {}
        for output_key, request_key in (
            ("feature_ms2_link_audit", "feature_ms2_link_audit"),
            ("accepted_chromatographic_feature_table", "ms_feature_table"),
        ):
            value = str(outputs.get(output_key) or "")
            if value and Path(value).is_file():
                setattr(record.request, request_key, value)

    def _finish_review(
        self, record: RunRecord, step: str, message: str, details: dict[str, object]
    ) -> None:
        self.runtime.emit_event(record, step, "running", message, details)
        record.artifacts.pop("active_review_checkpoint", None)
        self.runtime.set_run_status(record, "created", message)

    @staticmethod
    def _validate_action(action: str, supported: set[str]) -> None:
        if action not in supported:
            raise ValueError("unsupported_checkpoint_action")

    @staticmethod
    def _positive_number(value: str, label: str) -> None:
        try:
            if float(value) <= 0:
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"{label}_must_be_positive_number") from exc
