from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig


class DadBackgroundExportTests(unittest.TestCase):
    def test_agent_preserves_validated_cached_bridge_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "sample.wiff"
            raw.write_bytes(b"wiff")
            dad_dir = root / "dad-probe"
            dad_dir.mkdir()
            dad_csv = dad_dir / "dad_chromatogram.csv"
            dad_csv.write_text("rt_min,wavelength_nm,intensity\n0,280,1\n", encoding="utf-8")
            manifest = {
                "status": "complete_vendor_com_dad_export",
                "route": "analyst_com_background",
                "bridge_name": "PlantMS-DAD-Bridge",
                "bridge_process_bitness": 32,
                "dad_chromatogram_csv": str(dad_csv),
                "gui_automation_used": False,
            }
            manifest_path = dad_dir / "dad_auto_export_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            config = AppConfig(
                skill_dir=root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                config_path=root / "config.json",
                python_exe=Path(__import__("sys").executable),
            )
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="dad-cached-bridge",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(raw),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(root / "analysis"),
                    discovery_scope="dad_targeted",
                    dad_wavelengths="280",
                    dad_chromatogram=str(dad_csv),
                ),
            )

            self.assertTrue(agent._ensure_dad_chromatogram(record))
            self.assertEqual(record.artifacts["dad_auto_export_manifest"], str(manifest_path))
            event = next(item for item in record.events if item["step"] == "dad_source")
            self.assertEqual(event["bridge_name"], "PlantMS-DAD-Bridge")

    def test_agent_accepts_complete_background_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "sample.wiff"
            raw.write_bytes(b"wiff")
            analysis = root / "analysis"
            config = AppConfig(
                skill_dir=root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                config_path=root / "config.json",
                python_exe=Path(__import__("sys").executable),
            )
            scripts = config.skill_dir / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "run_analyst_com_dad_export.py").write_text("# fixture\n", encoding="utf-8")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="dad-background",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(raw),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(analysis),
                    discovery_scope="dad_targeted",
                    target_compound_classes="hydroxycinnamic_acids",
                    dad_wavelengths="320",
                ),
            )
            agent._save(record)

            def fake_run(_record: RunRecord, command: list[str], _label: str) -> SimpleNamespace:
                out_dir = Path(command[command.index("--out-dir") + 1])
                out_dir.mkdir(parents=True, exist_ok=True)
                dad_csv = out_dir / "dad_chromatogram.csv"
                dad_csv.write_text("rt_min,320 nm\n0,1\n1,10\n", encoding="utf-8")
                (out_dir / "dad_auto_export_status.csv").write_text("status\ncomplete\n", encoding="utf-8")
                (out_dir / "dad_auto_export_manifest.json").write_text(
                    json.dumps(
                        {
                            "status": "complete_vendor_com_dad_export",
                            "route": "analyst_com_background",
                            "gui_automation_used": False,
                            "dad_chromatogram_csv": str(dad_csv),
                        }
                    ),
                    encoding="utf-8",
                )
                return SimpleNamespace(returncode=0)

            with patch.object(agent, "_run_command", side_effect=fake_run):
                self.assertTrue(agent._ensure_dad_chromatogram(record))

            self.assertTrue(Path(record.request.dad_chromatogram).is_file())
            self.assertIn("dad_auto_export_manifest", record.artifacts)
            event = next(item for item in record.events if item["step"] == "dad_source" and item["status"] == "complete")
            self.assertFalse(event["gui_automation_used"])

    def test_agent_preserves_preflight_method_block_without_claiming_dad_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "sample.wiff"
            raw.write_bytes(b"wiff")
            analysis = root / "analysis"
            config = AppConfig(
                skill_dir=root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                config_path=root / "config.json",
                python_exe=Path(__import__("sys").executable),
            )
            scripts = config.skill_dir / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "run_analyst_com_dad_export.py").write_text("# fixture\n", encoding="utf-8")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="dad-blocked",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(raw),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(analysis),
                    discovery_scope="dad_targeted",
                    dad_wavelengths="280",
                ),
            )
            agent._save(record)

            def fake_run(_record: RunRecord, command: list[str], _label: str) -> SimpleNamespace:
                out_dir = Path(command[command.index("--out-dir") + 1])
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "dad_auto_export_status.csv").write_text(
                    "status,reason\nblocked_method_or_license,analyst_msi_component_health_failed\n",
                    encoding="utf-8",
                )
                (out_dir / "dad_auto_export_manifest.json").write_text(
                    json.dumps(
                        {
                            "status": "blocked_method_or_license",
                            "route": "analyst_com_background",
                            "gui_automation_used": False,
                            "block_reason": "analyst_msi_component_health_failed",
                        }
                    ),
                    encoding="utf-8",
                )
                return SimpleNamespace(returncode=2)

            with patch.object(agent, "_run_command", side_effect=fake_run):
                self.assertFalse(agent._ensure_dad_chromatogram(record))

            self.assertEqual(record.artifacts["dad_source_status"], "blocked_method_or_license")
            self.assertFalse(record.request.dad_chromatogram)
            event = next(
                item
                for item in record.events
                if item["step"] == "dad_source" and item["status"] == "blocked_method_or_license"
            )
            self.assertIn("blocked before DAD/PDA extraction", event["message"])


if __name__ == "__main__":
    unittest.main()
