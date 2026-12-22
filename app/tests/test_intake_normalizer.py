from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig
from plantms_agent.intake_normalizer import normalize_with_ai


class _Responses:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=json.dumps(self.payload, ensure_ascii=False))


class IntakeNormalizerTests(unittest.TestCase):
    def test_literature_match_preferences_default_to_strict_for_old_runs(self) -> None:
        request = SampleRequest.from_dict(
            {
                "plant": "bluehoneysuckle",
                "plant_part": "fruit",
                "flower_state": "flower",
                "polarity": "POS",
            }
        )
        self.assertEqual(request.literature_ms1_match_mode, "ppm")
        self.assertEqual(request.literature_ms1_match_value, "10")
        self.assertEqual(request.literature_ms2_match_mode, "da")
        self.assertEqual(request.literature_ms2_match_value, "0.06")

    def test_literature_leading_three_is_valid_for_both_ms1_and_ms2(self) -> None:
        request = SampleRequest.from_dict(
            {
                "plant": "bluehoneysuckle",
                "plant_part": "fruit",
                "flower_state": "flower",
                "polarity": "POS",
                "raw_file": "sample.wiff",
                "raw_scan_file": "sample.wiff.scan",
                "analysis_dir": "analysis",
                "literature_ms1_match_mode": "leading_three",
                "literature_ms1_match_value": "3",
                "literature_ms2_match_mode": "leading_three",
                "literature_ms2_match_value": "3",
            }
        )
        self.assertNotIn("literature_ms1_match_value:invalid_for_leading_three", request.validate())
        self.assertNotIn("literature_ms2_match_value:invalid_for_leading_three", request.validate())

    def test_chinese_aliases_and_anthocyanin_state_are_local(self) -> None:
        request = SampleRequest.from_dict(
            {
                "plant": "蓝靛果",
                "plant_part": "果实",
                "flower_state": "含花青素",
                "polarity": "pos",
            }
        )
        self.assertEqual(request.plant, "bluehoneysuckle")
        self.assertEqual(request.plant_part, "fruit")
        self.assertEqual(request.flower_state, "flower")
        self.assertEqual(request.polarity, "POS")

    def test_unknown_chinese_can_be_normalized_by_ai_schema(self) -> None:
        responses = _Responses(
            {
                "plant_code": "ribes_nigrum",
                "plant_part_code": "fruit",
                "anthocyanin_state": "present",
                "confidence": 0.94,
                "reason": "黑加仑果实的常用稳定代码。",
            }
        )
        result = normalize_with_ai(
            AppConfig(),
            "黑加仑",
            "果实",
            "含花青素",
            "POS",
            client=SimpleNamespace(responses=responses),
        )
        self.assertEqual(result.status, "complete_ai_metadata_normalization")
        self.assertEqual(result.plant_code, "ribes_nigrum")
        self.assertEqual(result.legacy_flower_state, "flower")
        sent = json.loads(str(responses.calls[0]["input"]))
        self.assertNotIn("raw_file", sent)
        self.assertNotIn("analysis_dir", sent)

    def test_low_confidence_ai_result_requires_confirmation(self) -> None:
        responses = _Responses(
            {
                "plant_code": "unknown_berry",
                "plant_part_code": "fruit",
                "anthocyanin_state": "present",
                "confidence": 0.55,
                "reason": "中文名称存在多个物种解释。",
            }
        )
        result = normalize_with_ai(
            AppConfig(),
            "当地紫果",
            "果实",
            "含花青素",
            "POS",
            client=SimpleNamespace(responses=responses),
        )
        self.assertEqual(result.status, "blocked_ai_confirmation_required")

    def test_ai_cannot_override_explicit_anthocyanin_state(self) -> None:
        responses = _Responses(
            {
                "plant_code": "ribes_nigrum",
                "plant_part_code": "fruit",
                "anthocyanin_state": "absent",
                "confidence": 0.94,
                "reason": "Model contradicted the explicit user selection.",
            }
        )
        result = normalize_with_ai(
                AppConfig(),
                "黑加仑",
                "果实",
                "含花青素",
                "POS",
                client=SimpleNamespace(responses=responses),
            )
        self.assertEqual(result.anthocyanin_state, 'present')
        self.assertIn('保留人工值', result.reason)

    def test_unknown_chinese_anthocyanin_text_does_not_default_to_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="unknown-anthocyanin",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="花青素情况未知",
                    polarity="NEG",
                    raw_file=str(root / "sample.wiff"),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(root / "analysis"),
                ),
            )
            (config.run_root / record.run_id).mkdir(parents=True)
            agent._save(record)
            with mock.patch(
                "plantms_agent.application.run_preparation_service.normalize_with_ai",
                return_value=SimpleNamespace(
                    to_dict=lambda: {
                        "status": "blocked_ai_confirmation_required",
                        "source": "ai",
                        "confidence": 0.4,
                        "reason": "Anthocyanin state is ambiguous.",
                        "scientific_authority": "metadata_routing_only",
                    }
                ),
            ) as normalizer:
                self.assertFalse(agent._normalize_request_metadata(record))
            normalizer.assert_called_once()
            self.assertEqual(record.request.flower_state, "花青素情况未知")
            self.assertEqual(record.status, "needs_user")

    def test_existing_inputs_are_not_reused_without_explicit_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            analysis = root / "analysis"
            analysis.mkdir()
            stale = analysis / "other_sample.mzML"
            stale.write_text("stale", encoding="utf-8")
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="isolation",
                request=SampleRequest(
                    plant="citron",
                    plant_part="peel",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(root / "current.wiff"),
                    raw_scan_file=str(root / "current.wiff.scan"),
                    analysis_dir=str(analysis),
                ),
            )
            agent._resolve_existing_analysis_inputs(record)
            self.assertEqual(record.request.mzml, "")
            self.assertNotIn("auto_detected_mzml", record.artifacts)

    def test_user_can_confirm_low_confidence_metadata_and_resume_same_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="metadata-confirmation",
                status="needs_user",
                request=SampleRequest(
                    plant="红色菇娘果",
                    plant_part="fruit",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(root / "sample.wiff"),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(root / "analysis"),
                ),
                blockers=["blocked_ai_confirmation_required"],
            )
            run_dir = config.run_root / record.run_id
            run_dir.mkdir(parents=True)
            artifact = run_dir / "metadata_normalization.json"
            artifact.write_text(
                json.dumps(
                    {
                        "status": "blocked_ai_confirmation_required",
                        "plant_code": "physalis_sp",
                        "plant_part_code": "fruit",
                        "anthocyanin_state": "absent",
                        "confidence": 0.68,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            record.artifacts["metadata_normalization"] = str(artifact)
            agent._save(record)

            with mock.patch.object(agent, "execute_run") as execute:
                resumed = agent.confirm_metadata_normalization(record.run_id, background=False)

            execute.assert_called_once_with(record.run_id)
            self.assertEqual(resumed.run_id, record.run_id)
            self.assertEqual(resumed.status, "running")
            self.assertEqual(resumed.request.plant, "physalis_sp")
            self.assertEqual(resumed.request.plant_part, "fruit")
            self.assertEqual(resumed.request.flower_state, "nonflower")
            self.assertNotIn("blocked_ai_confirmation_required", resumed.blockers)
            confirmed = json.loads(artifact.read_text(encoding="utf-8"))
            self.assertTrue(confirmed["user_confirmed"])

    def test_proteowizard_resume_rechecks_dependency_before_continuing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="conversion-dependency",
                status="needs_user",
                request=SampleRequest(
                    plant="physalis_sp",
                    plant_part="fruit",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(root / "sample.wiff"),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(root / "analysis"),
                ),
                blockers=["blocked_missing_proteowizard"],
            )
            (config.run_root / record.run_id).mkdir(parents=True)
            agent._save(record)
            msconvert = root / "ProteoWizard" / "msconvert.exe"
            msconvert.parent.mkdir()
            msconvert.write_bytes(b"stub")

            with (
                mock.patch(
                    "plantms_agent.application.conversion_service.discover_external_tools",
                    return_value={"proteowizard": {"path": str(msconvert)}},
                ),
                mock.patch.object(agent, "execute_run") as execute,
            ):
                resumed = agent.resume_after_proteowizard_install(record.run_id, background=False)

            execute.assert_called_once_with(record.run_id)
            self.assertEqual(resumed.status, "running")
            self.assertNotIn("blocked_missing_proteowizard", resumed.blockers)

    def test_missing_proteowizard_blocks_before_starting_conversion_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="missing-conversion-dependency",
                status="running",
                request=SampleRequest(
                    plant="physalis_sp",
                    plant_part="fruit",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file=str(root / "sample.wiff"),
                    raw_scan_file=str(root / "sample.wiff.scan"),
                    analysis_dir=str(root / "analysis"),
                ),
            )

            with (
                mock.patch(
                    "plantms_agent.application.conversion_service.discover_external_tools",
                    return_value={},
                ),
                mock.patch.object(agent, "_run_command") as run_command,
            ):
                agent._run_conversion_if_needed(record)

            run_command.assert_not_called()
            self.assertEqual(record.status, "needs_user")
            self.assertIn("blocked_missing_proteowizard", record.blockers)

    def test_recent_duplicate_request_reuses_unfinished_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            payload = {
                "plant": "红色菇娘果",
                "plant_part": "fruit",
                "flower_state": "nonflower",
                "polarity": "NEG",
                "raw_file": str(root / "sample.wiff"),
                "raw_scan_file": str(root / "sample.wiff.scan"),
                "analysis_dir": "",
                "run_mode": "final_pipeline",
            }
            record = RunRecord(
                run_id="existing-run",
                status="needs_user",
                request=SampleRequest.from_dict(payload),
                blockers=["blocked_ai_confirmation_required"],
            )
            (config.run_root / record.run_id).mkdir(parents=True)
            agent._save(record)

            duplicate = agent.find_recent_duplicate(payload)

            self.assertIsNotNone(duplicate)
            self.assertEqual(duplicate.run_id, record.run_id)
            changed = dict(payload, polarity="POS")
            self.assertIsNone(agent.find_recent_duplicate(changed))

    def test_silent_command_emits_heartbeat_without_waiting_for_output_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="silent-heartbeat",
                status="running",
                request=SampleRequest(
                    plant="test",
                    plant_part="fruit",
                    flower_state="nonflower",
                    polarity="NEG",
                    raw_file="sample.wiff",
                    raw_scan_file="sample.wiff.scan",
                    analysis_dir=str(root / "analysis"),
                ),
            )
            (config.run_root / record.run_id).mkdir(parents=True)
            agent._save(record)

            result = agent._run_command(
                record,
                [sys.executable, "-c", "import time; time.sleep(3.2)"],
                "silent_process",
            )

            self.assertEqual(result.returncode, 0)
            heartbeat_events = [
                event
                for event in record.events
                if event.get("step") == "silent_process"
                and event.get("status") == "running"
                and "elapsed_seconds" in event
            ]
            self.assertTrue(heartbeat_events)


if __name__ == "__main__":
    unittest.main()
