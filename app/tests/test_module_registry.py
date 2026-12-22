from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plantms_agent.module_registry import LANDED_STATUSES, assess_module_capabilities
from plantms_agent.planner import derive_planner_state


class ModuleRegistryTests(unittest.TestCase):
    def test_report_covers_core_and_missing_control_modules(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "sample.wiff"
            scan = root / "sample.wiff.scan"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")
            record = {
                "run_id": "r1",
                "status": "blocked",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": str(raw),
                    "raw_scan_file": str(scan),
                    "analysis_dir": str(root / "analysis"),
                    "run_mode": "final_pipeline",
                },
            }
            state = derive_planner_state(record)
            report = assess_module_capabilities(
                record,
                current_stage=state.current_stage,
                completed_stages=state.completed_stages,
                knowledge_base_dir=root / "knowledge_base",
                tools_dir=root / "tools",
                skill_dir=Path(__file__).resolve().parents[2] / "skill",
            )
            modules = {row["key"]: row for row in report["modules"]}
            self.assertGreaterEqual(report["module_count"], 12)
            self.assertEqual(modules["sample_intake"]["decision"], "run_now")
            self.assertEqual(modules["blank_qc_evidence"]["landing_status"], "blocked_missing_input")
            self.assertEqual(modules["blank_qc_evidence"]["decision"], "continue_with_limits")
            self.assertTrue(all(row["landing_status"] in LANDED_STATUSES for row in report["modules"]))

    def test_identity_module_reports_missing_library_as_partial(self) -> None:
        record = {"request": {}, "artifacts": {}}
        completed = {
            "sample_intake",
            "raw_conversion",
            "environment_preflight",
            "feature_detection",
            "feature_ms2_linkage",
            "target_backsearch",
            "eic_audit",
        }
        with tempfile.TemporaryDirectory() as temp:
            report = assess_module_capabilities(
                record,
                current_stage="identity_evidence",
                completed_stages=completed,
                knowledge_base_dir=Path(temp),
            )
        identity = next(row for row in report["modules"] if row["key"] == "identity_evidence")
        self.assertEqual(identity["landing_status"], "usable_partial")
        self.assertEqual(identity["recommended_route"], "pubchem_and_literature_without_library")

    def test_report_uses_real_artifact_names_and_checks_scripts(self) -> None:
        skill_dir = Path(__file__).resolve().parents[2] / "skill"
        report = assess_module_capabilities(
            {"request": {}, "artifacts": {}},
            current_stage="sample_intake",
            completed_stages=(),
            skill_dir=skill_dir,
        )
        modules = {row["key"]: row for row in report["modules"]}
        self.assertEqual(report["schema_version"], 2)
        self.assertIn("analysis_toolchain_preflight.json", modules["environment_preflight"]["expected_artifacts"])
        self.assertIn("human_like_reviewed_master.csv", modules["scientific_gates"]["expected_artifacts"])
        self.assertTrue(all(row["implementation_status"] == "implemented" for row in report["modules"]))
        self.assertTrue(all(not row["missing_scripts"] for row in report["modules"]))


if __name__ == "__main__":
    unittest.main()
