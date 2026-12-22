from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig


ROOT = Path(__file__).resolve().parents[2]
OVERVIEW_SCRIPT = ROOT / "skill" / "scripts" / "build_feature_detection_overview.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class FeatureDetectionCheckpointTests(unittest.TestCase):
    def test_overview_writes_large_image_and_review_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            feature_table = root / "features.csv"
            out = root / "out"
            write_csv(
                feature_table,
                [
                    {
                        "feature_id": "F1",
                        "rt_start_min": "1.0",
                        "rt_apex_min": "1.1",
                        "rt_end_min": "1.2",
                        "mz": "301.1",
                        "area": "10000",
                        "peak_shape": "pass",
                        "peak_shape_flags": "",
                        "feature_detection_pass": "standard_pass",
                    },
                    {
                        "feature_id": "F2",
                        "rt_start_min": "2.0",
                        "rt_apex_min": "2.1",
                        "rt_end_min": "2.3",
                        "mz": "401.2",
                        "area": "5000",
                        "peak_shape": "review",
                        "peak_shape_flags": "split_or_shoulder_peak",
                        "feature_detection_pass": "high_recall_rescue",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(OVERVIEW_SCRIPT), "--feature-table", str(feature_table), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertGreater((out / "feature_detection_overview.png").stat().st_size, 1000)
            summary = json.loads((out / "feature_detection_checkpoint_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["feature_rows"], 2)
            self.assertEqual(summary["peak_shape_status_counts"], {"pass": 1, "review": 1})
            with (out / "feature_detection_review_queue.csv").open(newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[1]["review_priority"], "P1")

    def test_checkpoint_pauses_and_continue_uses_accepted_feature_table(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mzml = root / "sample.mzML"
            mzml.write_text("mzML", encoding="utf-8")
            config = AppConfig(
                skill_dir=ROOT / "skill",
                run_root=root / "runs",
                config_path=root / "config.json",
            )
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="checkpoint-run",
                status="running",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file="sample.wiff",
                    raw_scan_file="sample.wiff.scan",
                    analysis_dir=str(root / "analysis"),
                    mzml=str(mzml),
                    review_checkpoints="feature_detection",
                ),
            )
            agent._save(record)

            def fake_run(current: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
                if label.startswith("feature_detection_preflight"):
                    out = Path(command[command.index("--out-dir") + 1])
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "analysis_toolchain_preflight.json").write_text("{}", encoding="utf-8")
                elif label.startswith("feature_detection_checkpoint"):
                    out = Path(command[command.index("--out-dir") + 1])
                    write_csv(
                        out / "openms_features_standard.csv",
                        [{"feature_id": "F1", "rt_apex_min": "1", "mz": "100", "area": "10", "peak_shape": "pass"}],
                    )
                    (out / "openms_feature_detection_manifest.json").write_text("{}", encoding="utf-8")
                else:
                    out = Path(command[command.index("--out-dir") + 1])
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "feature_detection_overview.png").write_bytes(b"png")
                    write_csv(out / "feature_detection_review_queue.csv", [{"feature_id": "F1"}])
                    (out / "feature_detection_checkpoint_summary.json").write_text(
                        json.dumps({"feature_rows": 1, "peak_shape_status_counts": {"pass": 1}}), encoding="utf-8"
                    )
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch.object(agent, "_run_command", side_effect=fake_run):
                self.assertTrue(agent._pause_for_feature_detection_checkpoint(record))
            paused = agent.load_run(record.run_id)
            self.assertEqual(paused.status, "paused_review")
            accepted = Path(paused.artifacts["feature_detection_checkpoint_feature_table"])
            self.assertTrue(accepted.is_file())

            with patch("plantms_agent.agent_core.threading.Thread") as thread:
                resumed = agent.resume_feature_detection_checkpoint(record.run_id, "continue", background=True)
            self.assertEqual(resumed.status, "created")
            self.assertEqual(resumed.request.ms_feature_table, str(accepted))
            self.assertIn("feature_detection", resumed.request.approved_checkpoints)
            thread.assert_called_once()

    def test_rerun_creates_new_revision_without_overwriting_old_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = AppConfig(skill_dir=ROOT / "skill", run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            old = root / "analysis" / "checkpoints" / "feature_detection" / "revision_00" / "openms" / "openms_features_standard.csv"
            old.parent.mkdir(parents=True)
            old.write_text("feature_id\nF1\n", encoding="utf-8")
            record = RunRecord(
                run_id="rerun",
                status="paused_review",
                request=SampleRequest(
                    plant="citron", plant_part="peel", flower_state="nonflower", polarity="NEG",
                    raw_file="sample.wiff", raw_scan_file="sample.wiff.scan", analysis_dir=str(root / "analysis"),
                    review_checkpoints="feature_detection",
                ),
                artifacts={"feature_detection_checkpoint_feature_table": str(old)},
            )
            agent._save(record)
            with patch("plantms_agent.agent_core.threading.Thread"):
                resumed = agent.resume_feature_detection_checkpoint("rerun", "rerun", noise_threshold="250", background=True)
            self.assertEqual(resumed.request.feature_detection_checkpoint_revision, 1)
            self.assertEqual(resumed.request.feature_detection_noise_threshold, "250")
            self.assertTrue(old.is_file())


if __name__ == "__main__":
    unittest.main()
