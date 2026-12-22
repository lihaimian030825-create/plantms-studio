#!/usr/bin/env python
from __future__ import annotations

import importlib.util
import json
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
AGENT_SCRIPT = SKILL_DIR / "scripts" / "run_lcmsms_analysis_agent.py"
PIPELINE_SCRIPT = SKILL_DIR / "scripts" / "run_final_lcmsms_pipeline.py"
WORKFLOW_GATE_SCRIPT = SKILL_DIR / "scripts" / "build_workflow_gate_manifest.py"
SELECT_TARGETS_SCRIPT = SKILL_DIR / "scripts" / "select_plant_literature_targets.py"
SCRIPT_ROLE_CATALOG_SCRIPT = SKILL_DIR / "scripts" / "build_script_role_catalog.py"
CANDIDATE_IDENTITY_SCRIPT = SKILL_DIR / "scripts" / "build_candidate_identity_assignment.py"


def load_pipeline_module():
    spec = importlib.util.spec_from_file_location("run_final_lcmsms_pipeline", PIPELINE_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("pipeline_module_load_failed")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LcmsmsAnalysisAgentTests(unittest.TestCase):
    def test_missing_metadata_stops_before_raw_processing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "opaque.wiff"
            scan = root / "opaque.wiff.scan"
            out = root / "analysis"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")

            result = subprocess.run(
                [
                    sys.executable,
                    str(AGENT_SCRIPT),
                    "--raw-file",
                    str(raw),
                    "--raw-scan-file",
                    str(scan),
                    "--polarity",
                    "NEG",
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            state = json.loads((out / "lcmsms_agent_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "blocked_missing_sample_metadata")
            self.assertFalse(state["raw_processing_started"])
            self.assertIn("plant", state["missing_fields"])
            self.assertIn("plant_part", state["missing_fields"])

    def test_chinese_citron_peel_metadata_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "LDL20250627-NEG8.wiff"
            scan = root / "LDL20250627-NEG8.wiff(1).scan"
            out = root / "analysis"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")

            result = subprocess.run(
                [
                    sys.executable,
                    str(AGENT_SCRIPT),
                    "--raw-file",
                    str(raw),
                    "--raw-scan-file",
                    str(scan),
                    "--plant",
                    "\u9999\u6a7c",
                    "--plant-part",
                    "\u679c\u76ae",
                    "--flower-state",
                    "nonflower",
                    "--polarity",
                    "NEG",
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            state = json.loads((out / "lcmsms_agent_state.json").read_text(encoding="utf-8"))
            manifest_path = Path(state["entry_gate_manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "entry_gate_passed_ready_for_conversion")
            self.assertEqual(manifest["route"]["parsed_plant_prefix"], "citron")
            self.assertEqual(manifest["route"]["parsed_plant_part"], "peel")
            self.assertEqual(manifest["route"]["sample_matrix"], "fruit")
            self.assertIn("citrus_citron_literature_rules", manifest["route"]["plant_rule_packages"])

    def test_anthocyanin_present_does_not_turn_fruit_into_flower_tissue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "opaque.wiff"
            scan = root / "opaque.wiff.scan"
            out = root / "analysis"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")
            result = subprocess.run(
                [
                    sys.executable,
                    str(AGENT_SCRIPT),
                    "--raw-file",
                    str(raw),
                    "--raw-scan-file",
                    str(scan),
                    "--plant",
                    "蓝靛果",
                    "--plant-part",
                    "果实",
                    "--flower-state",
                    "flower",
                    "--polarity",
                    "POS",
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            state = json.loads((out / "lcmsms_agent_state.json").read_text(encoding="utf-8"))
            manifest = json.loads(Path(state["entry_gate_manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(state["sample_metadata"]["anthocyanin_state"], "present")
            self.assertEqual(manifest["route"]["sample_matrix"], "fruit")
            self.assertEqual(manifest["route"]["anthocyanin_state"], "present")

    def test_unknown_chinese_plant_blocks_until_stable_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "sample-neg.wiff"
            scan = root / "sample-neg.wiff.scan"
            out = root / "analysis"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")

            result = subprocess.run(
                [
                    sys.executable,
                    str(AGENT_SCRIPT),
                    "--raw-file",
                    str(raw),
                    "--raw-scan-file",
                    str(scan),
                    "--plant",
                    "\u67d0\u690d\u7269",
                    "--plant-part",
                    "\u679c\u76ae",
                    "--flower-state",
                    "nonflower",
                    "--polarity",
                    "NEG",
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
            state = json.loads((out / "lcmsms_agent_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "blocked_invalid_sample_metadata")
            self.assertIn("plant_unmapped_to_stable_code", state["missing_fields"])
            self.assertFalse((out / "00_strict_entry_gate" / "strict_entry_gate_manifest.json").exists())

    def test_final_pipeline_rejects_polarity_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "sample.wiff"
            raw.write_bytes(b"raw")
            manifest_path = Path(tmp) / "strict_entry_gate_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "status": "pass",
                        "continue_allowed": True,
                        "raw_file": str(raw),
                        "route": {
                            "parsed_plant_prefix": "citron",
                            "parsed_plant_part": "fruit",
                            "parsed_flower_state": "nonflower",
                            "parsed_polarity": "NEG",
                        },
                    }
                ),
                encoding="utf-8",
            )
            pipeline = load_pipeline_module()
            with self.assertRaisesRegex(SystemExit, "blocked_entry_gate_polarity_conflict"):
                pipeline.validate_entry_gate_manifest(manifest_path, "POS", raw)

    def test_final_pipeline_rejects_raw_file_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gate_raw = root / "a.wiff"
            pipeline_raw = root / "b.wiff"
            gate_raw.write_bytes(b"a")
            pipeline_raw.write_bytes(b"b")
            manifest_path = root / "strict_entry_gate_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "status": "pass",
                        "continue_allowed": True,
                        "raw_file": str(gate_raw),
                        "route": {
                            "parsed_plant_prefix": "citron",
                            "parsed_plant_part": "fruit",
                            "parsed_flower_state": "nonflower",
                            "parsed_polarity": "NEG",
                        },
                    }
                ),
                encoding="utf-8",
            )
            pipeline = load_pipeline_module()
            with self.assertRaisesRegex(SystemExit, "blocked_entry_gate_raw_file_mismatch"):
                pipeline.validate_entry_gate_manifest(manifest_path, "NEG", pipeline_raw)

    def test_external_tool_landing_blocks_required_peakview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "external_tool_landing_ledger.csv"
            rows = [
                {"tool_route": "ProteoWizard", "landing_status": "complete", "evidence_artifacts": str(root / "pwiz.json")},
                {"tool_route": "SIRIUS", "landing_status": "blocked_method_or_license", "evidence_artifacts": str(root / "sirius.json")},
                {"tool_route": "MZmine", "landing_status": "usable_partial", "evidence_artifacts": str(root / "mzmine.json")},
                {
                    "tool_route": "PeakView/SCIEX OS/Analyst",
                    "landing_status": "usable_partial",
                    "evidence_artifacts": str(root / "peakview.json"),
                },
            ]
            with ledger.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=["tool_route", "landing_status", "evidence_artifacts"])
                writer.writeheader()
                writer.writerows(rows)
            pipeline = load_pipeline_module()
            blockers = pipeline.collect_external_tool_landing_blockers(ledger, peakview_required=True)
            self.assertTrue(any(row["tool_route"] == "PeakView/SCIEX OS/Analyst" for row in blockers))

    def test_plant_literature_target_selection_respects_polarity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            route = root / "analysis_route.json"
            route.write_text(
                json.dumps(
                    {
                        "plant_rule_packages": ["sea_buckthorn_literature_rules"],
                        "sample_matrix": "fruit",
                        "parsed_polarity": "POS",
                    }
                ),
                encoding="utf-8",
            )
            targets = root / "targets.csv"
            fieldnames = [
                "source_id",
                "plant_rule_package",
                "plant_part",
                "conservative_name",
                "ion_mode",
                "precursor_mz",
            ]
            with targets.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(
                    [
                        {
                            "source_id": "SBT_NEG",
                            "plant_rule_package": "sea_buckthorn_literature_rules",
                            "plant_part": "fruit",
                            "conservative_name": "negative target",
                            "ion_mode": "NEG",
                            "precursor_mz": "609.146",
                        },
                        {
                            "source_id": "SBT_POS",
                            "plant_rule_package": "sea_buckthorn_literature_rules",
                            "plant_part": "fruit",
                            "conservative_name": "positive target",
                            "ion_mode": "POS",
                            "precursor_mz": "611.161",
                        },
                    ]
                )
            out = root / "selected.csv"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SELECT_TARGETS_SCRIPT),
                    "--route",
                    str(route),
                    "--targets",
                    str(targets),
                    "--out",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            with out.open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["source_id"] for row in rows], ["SBT_POS"])

    def test_external_tool_landing_allows_optional_sirius_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "external_tool_landing_ledger.csv"
            rows = [
                {"tool_route": "ProteoWizard", "landing_status": "complete", "evidence_artifacts": str(root / "pwiz.json")},
                {"tool_route": "SIRIUS", "landing_status": "blocked_method_or_license", "evidence_artifacts": str(root / "sirius.json")},
                {"tool_route": "MZmine", "landing_status": "usable_partial", "evidence_artifacts": str(root / "mzmine.json")},
                {
                    "tool_route": "PeakView/SCIEX OS/Analyst",
                    "landing_status": "usable_partial",
                    "evidence_artifacts": str(root / "peakview.json"),
                },
            ]
            with ledger.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=["tool_route", "landing_status", "evidence_artifacts"])
                writer.writeheader()
                writer.writerows(rows)
            pipeline = load_pipeline_module()
            blockers = pipeline.collect_external_tool_landing_blockers(ledger, peakview_required=False)
            self.assertEqual(blockers, [])

    def test_peakview_escalation_controller_writes_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "candidates.csv"
            candidates.write_text("feature_id,mz,rt_min\nF1,100.0,1.0\n", encoding="utf-8")
            out = root / "out"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "run_peakview_escalation_controller.py"),
                    "--analysis-dir",
                    str(root),
                    "--out-dir",
                    str(out),
                    "--candidates",
                    str(candidates),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            summary = json.loads((out / "peakview_escalation_controller.json").read_text(encoding="utf-8"))
            self.assertIn("selected_route", summary)
            self.assertTrue((out / "peakview_escalation_controller.json").exists())

    def test_tool_retry_controller_writes_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "run_tool_retry_controller.py"),
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            summary = json.loads((out / "tool_retry_controller.json").read_text(encoding="utf-8"))
            self.assertIn("sirius", summary)
            self.assertIn("mzmine", summary)

    def test_workflow_gate_auto_detects_screenshot_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manual_dir = root / "senior_visible_targets"
            manual_dir.mkdir()
            manual = manual_dir / "senior_visible_targets_from_screenshot.csv"
            manual.write_text(
                "target_id,compound,target_mz,target_rt_min\nsenior_001,Gallic acid,169.0153,5.0\n",
                encoding="utf-8",
            )
            out = root / "gate"
            result = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_GATE_SCRIPT),
                    "--analysis-dir",
                    str(root),
                    "--out-dir",
                    str(out),
                    "--strict-final",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            summary = json.loads((out / "workflow_gate_manifest_summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["manual_targets_present"])
            self.assertTrue(summary["manual_targets_auto_detected"])
            self.assertIn(str(manual), summary["manual_targets_auto_detected_files"])
            with (out / "workflow_gate_manifest.csv").open(newline="", encoding="utf-8-sig") as handle:
                statuses = {row["step"]: row["status"] for row in csv.DictReader(handle)}
            self.assertEqual(statuses["strict_manual_target_backsearch"], "blocked_manual_target_backsearch_missing")
            # beyond_manual is a coverage-enhancement layer, not a base deliverable:
            # its absence must warn (non-fatal), not hard-block the manuscript tables.
            self.assertEqual(statuses["strict_beyond_manual_candidates"], "warn_beyond_manual_candidates_missing")
            # The missing manual-target back-search is a real deliverable and stays
            # fatal, so final reporting is still not allowed in this scenario.
            self.assertFalse(summary["final_reporting_allowed"])
            self.assertFalse(summary["beyond_reference_coverage_claim_allowed"])

    def test_final_pipeline_auto_detects_manual_target_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manual_dir = root / "senior_visible_targets"
            manual_dir.mkdir()
            manual = manual_dir / "senior_visible_targets_from_screenshot.csv"
            manual.write_text(
                "target_id,compound,target_mz,target_rt_min\nsenior_001,Gallic acid,169.0153,5.0\n",
                encoding="utf-8",
            )
            pipeline = load_pipeline_module()
            detected = pipeline.discover_manual_target_inputs(root, root / "final_pipeline_v1")
            self.assertEqual(detected, [manual])

    def test_script_role_catalog_marks_main_and_optional_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "catalog"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_ROLE_CATALOG_SCRIPT),
                    "--skill-dir",
                    str(SKILL_DIR),
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            with (out / "script_role_catalog.csv").open(newline="", encoding="utf-8") as handle:
                rows = {row["script"]: row for row in csv.DictReader(handle)}
            self.assertIn("run_final_lcmsms_pipeline.py", rows)
            self.assertEqual(rows["run_final_lcmsms_pipeline.py"]["decision_weight"], "decisive_for_all_full_runs")
            self.assertEqual(rows["run_sirius_validation.py"]["module"], "identity_annotation")
            self.assertEqual(rows["run_analyst_com_dad_export.py"]["module"], "peak_evidence")
            self.assertEqual(
                rows["run_analyst_com_dad_export.py"]["decision_weight"],
                "conditional_decisive_for_peak_evidence",
            )
            summary = json.loads((out / "script_role_catalog_summary.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(summary["script_count"], 90)

    def test_candidate_identity_assignment_is_conservative(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.csv"
            master.write_text(
                "feature_id,rt_min,precursor_mz,adduct,ion_mode,initial_annotation,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,5.0,611.1607,[M+H]+,Positive,flavonoid feature,303.0500:1000;465.1030:400,strict_ms1_ms2_same_peak_pass,peak_review_usable_needs_manual\n"
                "F2,6.0,300.0000,[M+H]+,Positive,unknown feature,100.0000:10,no_feature_match_10ppm_0p20min,peak_review_usable_needs_manual\n",
                encoding="utf-8",
            )
            targets = root / "targets.csv"
            targets.write_text(
                "source_id,compound_class,conservative_name,possible_exact_name,ion_mode,precursor_mz,diagnostic_ms2\n"
                "T1,anthocyanin,delphinidin rutinoside isomer,delphinidin-3-rutinoside,POS,611.1607,303.0500;465.1030\n",
                encoding="utf-8",
            )
            out = root / "identity"
            result = subprocess.run(
                [
                    sys.executable,
                    str(CANDIDATE_IDENTITY_SCRIPT),
                    "--master",
                    str(master),
                    "--targets",
                    str(targets),
                    "--polarity",
                    "POS",
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            with (out / "putative_identity_table.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["assigned_conservative_name"], "anthocyanin")
            self.assertEqual(rows[0]["assigned_name_level"], "family_or_isomer_target_supported")
            self.assertEqual(rows[0]["identity_name_independent_of_target_prior"], "no")
            self.assertIn("ms1_ms2_not_strict_same_peak", rows[1]["identity_blockers"])
            summary = json.loads((out / "candidate_identity_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["confirmed_level1_rows"], 0)


if __name__ == "__main__":
    unittest.main()
