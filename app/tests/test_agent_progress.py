from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig


class AgentProgressTests(unittest.TestCase):
    def test_startup_marks_expired_worker_as_interrupted_without_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="stale-run", status="running", updated_at=time.time() - 3600,
                request=SampleRequest(
                    plant="citron", plant_part="peel", flower_state="nonflower", polarity="NEG",
                    raw_file="sample.wiff", raw_scan_file="sample.wiff.scan", analysis_dir="analysis",
                ),
                artifacts={"completed_peak_table": "kept.csv"},
            )
            agent._save(record)
            recovered_agent = PlantMSAgent(config)
            recovered = recovered_agent.load_run("stale-run")
            self.assertEqual(recovered.status, "blocked")
            self.assertIn("interrupted_stale_worker", recovered.blockers)
            self.assertEqual(recovered.artifacts["completed_peak_table"], "kept.csv")
            self.assertEqual(recovered.events[-1]["step"], "recovery")

    def test_blank_analysis_dir_gets_a_unique_per_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent = PlantMSAgent(AppConfig(run_root=root / "runs", config_path=root / "config.json"))
            payload = {
                "plant": "jaboticaba",
                "plant_part": "peel",
                "flower_state": "nonflower",
                "polarity": "NEG",
                "raw_file": "sample.wiff",
                "raw_scan_file": "sample.wiff.scan",
                "analysis_dir": "",
                "run_mode": "final_pipeline",
                "target_compound_classes": "all",
            }

            with patch.object(agent, "execute_run"):
                first = agent.create_run(payload, background=False)
                second = agent.create_run(payload, background=False)

            first_dir = Path(first.request.analysis_dir)
            second_dir = Path(second.request.analysis_dir)
            self.assertEqual(first_dir, agent.run_dir(first.run_id) / "analysis")
            self.assertEqual(second_dir, agent.run_dir(second.run_id) / "analysis")
            self.assertNotEqual(first_dir, second_dir)
            self.assertTrue(first_dir.is_dir())
            self.assertTrue(second_dir.is_dir())
            self.assertNotIn("analysis_dir", first.request.validate())

    def test_state_save_retries_transient_windows_file_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent = PlantMSAgent(AppConfig(run_root=root / "runs", config_path=root / "config.json"))
            record = RunRecord(
                run_id="save-retry",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file="sample.wiff",
                    raw_scan_file="sample.wiff.scan",
                    analysis_dir="analysis",
                ),
            )
            real_replace = __import__("os").replace
            calls = 0

            def transient_replace(source: str | Path, destination: str | Path) -> None:
                nonlocal calls
                calls += 1
                if calls < 3:
                    raise PermissionError("transient Windows file lock")
                real_replace(source, destination)

            with patch("plantms_agent.application.run_repository.os.replace", side_effect=transient_replace), patch(
                "plantms_agent.application.run_repository.time.sleep"
            ):
                agent._save(record)

            self.assertEqual(calls, 3)
            self.assertTrue(agent.state_path(record.run_id).is_file())

    def test_candidate_progress_uses_current_run_total(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            analysis = root / "analysis"
            pipeline = analysis / "final_pipeline_v1"
            screening = pipeline / "01_feature_first_fresh_screening"
            eic_dir = pipeline / "01c_targeted_eic_peak_evidence" / "eic_images_and_audit" / "eic_images"
            review = pipeline / "06b_human_like_candidate_review"
            cards = review / "candidate_cards"
            for directory in (screening, eic_dir, review, cards):
                directory.mkdir(parents=True, exist_ok=True)
            (screening / "feature_first_fresh_initial_screening_candidates.csv").write_text(
                "feature_id\nF1\nF2\nF3\n",
                encoding="utf-8",
            )
            (review / "human_like_candidate_decisions.csv").write_text(
                "feature_id\nF1\nF2\nF3\n",
                encoding="utf-8",
            )
            for index in range(3):
                (eic_dir / f"{index}.png").write_bytes(b"png")
                (cards / f"{index}.md").write_text("card", encoding="utf-8")

            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="progress-run",
                status="running",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file="sample.wiff",
                    raw_scan_file="sample.wiff.scan",
                    analysis_dir=str(analysis),
                ),
            )
            agent._save(record)
            agent._poll_final_pipeline_progress(record, set())
            loaded = agent.load_run(record.run_id)
            progress = {(event["step"], event["message"]): event for event in loaded.events}
            self.assertEqual(progress[("peak", "EIC 峰图进度 3/3")]["status"], "complete")
            self.assertEqual(progress[("gate", "候选复核卡进度 3/3")]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
