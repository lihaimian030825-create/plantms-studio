from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.application.pipeline_service import PipelineService
from plantms_agent.application.report_package_service import ReportPackageService
from plantms_agent.application.run_lock import RunBusyError, run_operation_lock
from plantms_agent.config import AppConfig


class CompletionAndRunLockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = AppConfig(run_root=self.root / "runs", knowledge_base_dir=self.root / "kb",
                                config_path=self.root / "config.json")
        self.agent = PlantMSAgent(self.config)
        self.run_dir = self.config.run_root / "test-run"
        self.analysis = self.run_dir / "analysis"
        self.analysis.mkdir(parents=True)
        self.pipeline = self.analysis / "final_pipeline_v1"
        self.record = RunRecord("test-run", SampleRequest(
            plant="citron", plant_part="peel", flower_state="nonflower", polarity="NEG",
            raw_file=str(self.root / "sample.wiff"), raw_scan_file=str(self.root / "sample.wiff.scan"),
            analysis_dir=str(self.analysis), mzml="sample.mzML", mgf="sample.mgf",
            mdmsp="sample.msp", run_mode="final_pipeline",
        ), status="running")
        self.agent._save(self.record)
        self.agent.pipeline_service.build_command = mock.Mock(return_value=["fixture-worker"])
        self.agent.pipeline_service._resolve_existing = mock.Mock()

    def write_outputs(self, *, manifest: object = None, omit: str = "") -> None:
        self.pipeline.mkdir(exist_ok=True)
        for relative in PipelineService.REQUIRED_FINAL_OUTPUTS:
            if relative == omit:
                continue
            path = self.pipeline / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture\n", encoding="utf-8")
        payload = manifest if manifest is not None else {
            "status": "complete_postflight_verified", "final_reporting_allowed": True,
            "landing_blockers": [], "postflight_blockers": [], "steps": [],
        }
        (self.pipeline / "final_pipeline_manifest.json").write_text(json.dumps(payload), encoding="utf-8")

    def run_pipeline(self, callback=None) -> None:
        def worker(*_args):
            if callback:
                callback()
            return subprocess.CompletedProcess(["fixture-worker"], 0)
        with mock.patch.object(self.agent, "run_pipeline_command", side_effect=worker):
            self.agent.pipeline_service.run(self.record)

    def test_exit_zero_without_manifest_fails(self) -> None:
        self.run_pipeline()
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_manifest_missing", self.record.blockers)

    def test_old_manifest_cannot_make_new_run_complete(self) -> None:
        self.write_outputs()
        self.run_pipeline()
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_manifest_stale", self.record.blockers)

    def test_malformed_manifest_fails(self) -> None:
        self.run_pipeline(lambda: self.write_outputs(manifest=[]))
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_manifest_invalid", self.record.blockers)

    def test_missing_gate_fields_fail(self) -> None:
        self.run_pipeline(lambda: self.write_outputs(manifest={"status": "complete"}))
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_gates_missing", self.record.blockers)

    def test_both_gate_blocker_lists_are_preserved(self) -> None:
        self.run_pipeline(lambda: self.write_outputs(manifest={
            "status": "blocked", "landing_blockers": ["landing"], "postflight_blockers": ["postflight"],
        }))
        self.assertEqual(self.record.status, "blocked")
        self.assertIn("landing", self.record.blockers)
        self.assertIn("postflight", self.record.blockers)

    def test_unverified_status_cannot_complete(self) -> None:
        self.run_pipeline(lambda: self.write_outputs(manifest={
            "status": "complete", "landing_blockers": [], "postflight_blockers": [],
            "final_reporting_allowed": True,
        }))
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_not_verified", self.record.blockers)

    def test_missing_required_output_fails(self) -> None:
        self.run_pipeline(lambda: self.write_outputs(omit="final_master_evidence_table.csv"))
        self.assertEqual(self.record.status, "failed")
        self.assertIn("final_pipeline_outputs_missing", self.record.blockers)

    def test_verified_outputs_can_complete_and_package_has_hashes(self) -> None:
        self.run_pipeline(self.write_outputs)
        self.assertEqual(self.record.status, "running")
        ReportPackageService().collect(self.record)
        index = json.loads((self.analysis / "final_outputs" / "final_output_index.json").read_text())
        self.assertEqual(index["status"], "complete_final_output_package")
        self.assertTrue(all(len(item["sha256"]) == 64 and item["bytes"] > 0 for item in index["files"]))

    def test_partial_package_is_not_labelled_complete(self) -> None:
        self.write_outputs(omit="final_master_evidence_table.csv")
        ReportPackageService().collect(self.record)
        index = json.loads((self.analysis / "final_outputs" / "final_output_index.json").read_text())
        self.assertEqual(index["status"], "incomplete_final_output_package")

    def test_execute_run_does_not_turn_missing_outputs_into_complete(self) -> None:
        with mock.patch.multiple(self.agent,
            _validate_environment=mock.Mock(), _normalize_request_metadata=mock.Mock(return_value=True),
            _resolve_existing_analysis_inputs=mock.Mock(), _run_intake=mock.Mock(),
            _persist_analysis_preferences=mock.Mock(), _run_conversion_if_needed=mock.Mock(),
            _pause_for_feature_detection_checkpoint=mock.Mock(return_value=False),
            _pause_for_feature_ms2_linkage_checkpoint=mock.Mock(return_value=False),
            _pause_for_identity_evidence_checkpoint=mock.Mock(return_value=False),
            run_pipeline_command=mock.Mock(return_value=subprocess.CompletedProcess([], 0)),
        ):
            self.agent.execute_run(self.record.run_id)
        loaded = self.agent.load_run(self.record.run_id)
        self.assertEqual(loaded.status, "failed")
        self.assertIn("final_pipeline_manifest_missing", loaded.blockers)

    def test_source_snapshot_is_not_replaced_by_generated_input(self) -> None:
        payload = self.record.request.__dict__.copy()
        payload["analysis_dir"] = ""
        payload["ms_feature_table"] = str(self.root / "original.csv")
        with mock.patch.object(self.agent, "execute_run"):
            created = self.agent.create_run(payload, background=False)
        path = Path(created.artifacts["source_input_manifest"])
        before = path.read_bytes()
        created.request.ms_feature_table = str(Path(created.request.analysis_dir) / "checkpoints" / "generated.csv")
        self.agent._save(created)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(before)["inputs"]["ms_feature_table"], str((self.root / "original.csv").resolve()))

    def test_lock_excludes_second_caller_then_can_be_reused(self) -> None:
        with run_operation_lock(self.run_dir):
            with self.assertRaises(RunBusyError):
                with run_operation_lock(self.run_dir):
                    self.fail("second caller obtained lock")
            with mock.patch.object(self.agent, "_execute_run_locked") as execute:
                self.agent.execute_run(self.record.run_id)
                execute.assert_not_called()
        with run_operation_lock(self.run_dir):
            pass
        self.assertEqual((self.run_dir / ".operation.lock").stat().st_size, 1)

    def test_crash_releases_operating_system_lock(self) -> None:
        script = (
            "import os, sys; from pathlib import Path; "
            "from plantms_agent.application.run_lock import run_operation_lock; "
            "lease=run_operation_lock(Path(sys.argv[1])); lease.__enter__(); os._exit(0)"
        )
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.run_dir)], timeout=10,
                                capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        with run_operation_lock(self.run_dir):
            pass


if __name__ == "__main__":
    unittest.main()
