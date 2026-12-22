from __future__ import annotations

import unittest
import sys
import tempfile
from pathlib import Path

from plantms_agent.config import AppConfig
from plantms_agent.agent_core import RunRecord, SampleRequest
from plantms_agent.application.input_resolver import AnalysisInputResolver
from plantms_agent.application.checkpoint_review_service import CheckpointReviewService
from plantms_agent.application.checkpoint_service import CheckpointService
from plantms_agent.application.command_service import CommandService
from plantms_agent.application.conversion_service import ConversionService
from plantms_agent.application.dad_service import DadService
from plantms_agent.application.pipeline_service import PipelineService
from plantms_agent.application.report_package_service import ReportPackageService
from plantms_agent.application.run_preparation_service import RunPreparationService
from plantms_agent.infrastructure.process_executor import ProcessExecutor
from plantms_agent.module_registry import MODULE_SPECS


class ArchitectureContractTests(unittest.TestCase):
    def test_registered_scripts_exist(self) -> None:
        config = AppConfig.load()
        missing = [
            script
            for spec in MODULE_SPECS
            for script in spec.scripts
            if not (config.scripts_dir / script).is_file()
        ]
        self.assertEqual(missing, [])

    def test_removed_one_off_trials_are_not_production_scripts(self) -> None:
        scripts_dir = Path(__file__).resolve().parents[2] / "skill" / "scripts"
        self.assertFalse((scripts_dir / "benchmark_activity_content_extraction.py").exists())
        self.assertFalse((scripts_dir / "run_three_route_paper_trial.py").exists())

    def test_architecture_contract_is_shipped(self) -> None:
        project_root = Path(__file__).resolve().parents[2]
        self.assertTrue((project_root / "docs" / "architecture" / "plantms-architecture.md").is_file())
        self.assertEqual(RunRecord.__module__, "plantms_agent.domain.run_record")
        self.assertEqual(SampleRequest.__module__, "plantms_agent.domain.sample_request")

    def test_workflow_details_are_owned_by_application_services(self) -> None:
        expected_modules = {
            CheckpointReviewService: "plantms_agent.application.checkpoint_review_service",
            CheckpointService: "plantms_agent.application.checkpoint_service",
            CommandService: "plantms_agent.application.command_service",
            ConversionService: "plantms_agent.application.conversion_service",
            DadService: "plantms_agent.application.dad_service",
            PipelineService: "plantms_agent.application.pipeline_service",
            RunPreparationService: "plantms_agent.application.run_preparation_service",
        }
        for service, module_name in expected_modules.items():
            self.assertEqual(service.__module__, module_name)

        source = (Path(__file__).resolve().parents[1] / "plantms_agent" / "agent_core.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("run_lcmsms_analysis_agent.py", source)
        self.assertNotIn("run_final_lcmsms_pipeline.py", source)

    def test_presentation_does_not_launch_processes_directly(self) -> None:
        presentation = (
            Path(__file__).resolve().parents[1] / "plantms_agent" / "desktop_fluent_app.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("import subprocess", presentation)
        self.assertNotIn("subprocess.run", presentation)
        self.assertNotIn("subprocess.Popen", presentation)

    def test_process_executor_owns_subprocess_launch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "worker.log"
            with log_path.open("w", encoding="utf-8") as handle:
                returncode = ProcessExecutor().run(
                    [sys.executable, "-c", "print('plantms-worker-contract')"],
                    handle,
                    poll_seconds=0.05,
                )
            self.assertEqual(returncode, 0)
            self.assertIn("plantms-worker-contract", log_path.read_text(encoding="utf-8"))

    def test_analysis_input_resolver_prefers_newest_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            analysis = root / "analysis"
            analysis.mkdir()
            older = analysis / "old.mgf"
            newer = analysis / "new.mgf"
            older.write_text("old", encoding="utf-8")
            newer.write_text("new", encoding="utf-8")
            older.touch()
            newer.touch()
            request = SampleRequest(
                plant="citron", plant_part="peel", flower_state="nonflower", polarity="NEG",
                raw_file=str(root / "sample.wiff"), raw_scan_file=str(root / "sample.wiff.scan"),
                analysis_dir=str(analysis), reuse_existing_analysis_inputs=True,
            )
            self.assertEqual(AnalysisInputResolver().resolve(request)["mgf"], str(newer))

    def test_report_package_service_collects_landed_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            analysis = Path(directory)
            pipeline = analysis / "final_pipeline_v1"
            pipeline.mkdir()
            manifest = pipeline / "final_pipeline_manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            request = SampleRequest(
                plant="citron", plant_part="peel", flower_state="nonflower", polarity="NEG",
                raw_file="sample.wiff", raw_scan_file="sample.wiff.scan", analysis_dir=str(analysis),
            )
            record = RunRecord(run_id="report-contract", request=request)
            ReportPackageService().collect(record)
            self.assertEqual(record.artifacts["final_pipeline_manifest"], str(manifest))
            self.assertTrue((analysis / "final_outputs" / "final_output_index.json").is_file())


if __name__ == "__main__":
    unittest.main()
