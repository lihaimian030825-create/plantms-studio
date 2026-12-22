from __future__ import annotations

import csv
import hashlib
import importlib.util
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skill/scripts"
spec = importlib.util.spec_from_file_location("group_matcher", SCRIPTS / "run_group_ms_screening.py")
group = importlib.util.module_from_spec(spec)
spec.loader.exec_module(group)
from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.application.cache_cleanup_service import CacheCleanupService
from plantms_agent.application.report_package_service import ReportPackageService
from plantms_agent.config import AppConfig


def csv_file(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class GroupMatcherTests(unittest.TestCase):
    def feature(self, fragments="100:1000;150:500;200:250", mz="300", **extra):
        return {"feature_id": "F1", "feature_mz": mz, "feature_rt": "1", "mgf_link_status": "linked_ms2", "top_ms2_fragments": fragments, **extra}

    def reference(self, fragments=(100.01, 150.01), mz=300, name="candidate", **extra):
        return {"precursor_mz": mz, "fragment_masses": list(fragments), "compound_name": name, "polarity": "POS", "match_source": "literature", "reference_id": name, "reference_file": "fixture.csv", "reference_sha256": "fixture", "source_location": "row 2", "doi": "10.0000/fixture", **extra}

    def match(self, feature, refs):
        return group.match_rows([feature], sorted(refs, key=lambda r: r["precursor_mz"]), 10, .06, "POS")[0]

    def test_two_fragments_pass_without_cosine_or_coverage_gate(self):
        rows = self.match(self.feature(), [self.reference(fragments=(100.01, 150.01, 400, 450, 500))])
        self.assertEqual(rows[0]["ms2_matched_count"], 2)
        self.assertEqual(rows[0]["screening_status"], "group_ms1_adaptive_fragment_screening_only")

    def test_ms1_strict_ppm_has_no_absolute_da_rescue(self):
        self.assertEqual(self.match(self.feature(mz="300.004"), [self.reference()]), [])
        accepted = self.match(self.feature(mz="300.003"), [self.reference()])
        self.assertEqual(float(accepted[0]["ms1_error_ppm"]), 10)

    def test_two_means_unique_not_repeated_or_precursor(self):
        self.assertEqual(self.match(self.feature("100:999;100:1;300:99"), [self.reference(fragments=(100, 150, 300))]), [])
        self.assertEqual(group.masses("100:9000;150:9000"), [100, 150])
        self.assertEqual(group.masses("100:0;150:-1;200:nan"), [])

    def test_tolerance_is_continuous_not_bin_membership(self):
        self.assertEqual(len(self.match(self.feature("100.024:1;150:1"), [self.reference(fragments=(100.026, 150.06))])), 1)
        self.assertEqual(self.match(self.feature("100:1;150:1"), [self.reference(fragments=(100, 150.0602))]), [])

    def test_pairing_is_maximum_count_and_minimum_error(self):
        rng = random.Random(101007)
        for _ in range(40):
            observed = sorted(set(round(rng.uniform(100, 100.2), 4) for _ in range(3)))
            reference = sorted(set(round(rng.uniform(100, 100.2), 4) for _ in range(4)))
            best = (0, 0.)
            for n in range(1, min(len(observed), len(reference)) + 1):
                for obs in itertools.combinations(observed, n):
                    for ref in itertools.permutations(reference, n):
                        if all(abs(a - b) <= .06 + 1e-10 for a, b in zip(obs, ref)):
                            best = max(best, (n, -sum(abs(a - b) for a, b in zip(obs, ref))))
            pairs = group.fragment_pairs(observed, reference, .06)
            self.assertEqual(len(pairs), best[0])
            self.assertAlmostEqual(sum(abs(p["error_da"]) for p in pairs), -best[1], places=7)

    def test_count_is_first_sort_key_then_ms1_error_then_ms2_error(self):
        refs = [self.reference(mz=300, name="two"), self.reference(fragments=(100.02, 150.02, 200.02), mz=300.001, name="three_less_ms1_error"), self.reference(fragments=(100, 150, 200), mz=300.002, name="three_more_ms1_error")]
        rows = self.match(self.feature(), refs)
        self.assertEqual([r["candidate_name"] for r in rows], ["three_less_ms1_error", "three_more_ms1_error", "two"])
        self.assertEqual(len(json.loads(rows[0]["ms2_pairs_json"])), 3)

    def test_polarity_adduct_conflicts_rejected_missing_metadata_flagged(self):
        self.assertEqual(self.match(self.feature(), [self.reference(polarity="NEG")]), [])
        self.assertEqual(self.match(self.feature(adduct="[M+H]+"), [self.reference(adduct="[M+Na]+")]), [])
        rows = self.match(self.feature(), [self.reference(polarity="")])
        self.assertIn("reference_polarity_unreported", rows[0]["review_flags"])

    def test_ambiguous_link_does_not_enter_matching(self):
        self.assertEqual(self.match(self.feature(mgf_link_status="ambiguous_ms2_link"), [self.reference()]), [])


class GroupRouteIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.analysis = self.root / "runs/run/analysis"
        self.analysis.mkdir(parents=True)
        self.raw = self.root / "fixture.wiff"
        self.raw.write_bytes(b"synthetic test source, not experimental raw")
        Path(str(self.raw)+'.scan').write_bytes(b'synthetic companion for source binding')
        self.mgf = self.root / "sample.mgf"
        self.mgf.write_text("BEGIN IONS\nTITLE=query\nSCANS=1\nPEPMASS=300\nRTINSECONDS=60\n100 1000\n150 500\n200 100\nEND IONS\n")
        self.features = self.root / "features.csv"
        csv_file(self.features, [{"feature_id": "F1", "mz": "300", "rt_min": "1", "rt_start_min": ".8", "rt_end_min": "1.2"}])
        self.literature = self.root / "literature.csv"
        csv_file(self.literature, [{"precursor_mz": "300", "fragments": "100.01;150.01", "compound_name": "fixture_candidate", "polarity": "POS", "doi": "10.0000/fixture", 'source_id': 'synthetic', 'source_location': 'synthetic table row 1', 'xml_sha256': 'synthetic_fixture', 'review_record_sha256': 'synthetic_fixture', 'library_version': 'synthetic_test', 'screening_eligible': 'true', 'evidence_review_status': 'source_checked_screening', 'precursor_mass_role': 'explicit_observed_column', 'fragment_semantics': 'product_ion_column'}])
        (self.root / "library_manifest.json").write_text(json.dumps({
            "sha256": hashlib.sha256(self.literature.read_bytes()).hexdigest(),
            "library_version": "synthetic_test",
        }))
        self.public = self.root / "reference.mgf"
        self.public.write_text("BEGIN IONS\nNAME=fixture_public\nPEPMASS=300\nIONMODE=Positive\n100.01 100\n150.01 50\nEND IONS\n")
        self.gate = self.analysis / "entry.json"
        self.gate.write_text(json.dumps({"status": "pass", "continue_allowed": True, "raw_file": str(self.raw), "route": {"parsed_plant_prefix": "citron", "parsed_plant_part": "peel", "parsed_flower_state": "nonflower", "parsed_polarity": "POS"}}))
        self.state = self.analysis / "state.json"
        self.state.write_text(json.dumps({"status": "entry_gate_passed_ready_for_conversion", "continue_allowed": True, "entry_gate_manifest": str(self.gate), "sample_metadata": {"plant_code": "citron", "plant_part_code": "peel", "flower_state": "nonflower", "polarity": "POS", "structured_sample_label": "fixture"}}))
        self.output = self.analysis / "group_ms_pipeline_v1"
        self.request = SampleRequest(plant="citron", plant_part="peel", flower_state="nonflower", polarity="POS", raw_file=str(self.raw), raw_scan_file=str(self.root / "fixture.scan"), analysis_dir=str(self.analysis), mgf=str(self.mgf), mzml="fixture.mzML", ms_feature_table=str(self.features), run_mode="final_pipeline", analysis_profile="group_ms_match")

    def execute(self, sources="public,literature"):
        worker = Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Programs' / 'PlantMS Studio' / 'PlantMS-Worker.exe'
        command = [str(worker), str(SCRIPTS / "run_group_ms_screening.py"), "--analysis-dir", str(self.analysis), "--out-dir", str(self.output), "--agent-state", str(self.state), "--entry-gate-manifest", str(self.gate), "--raw-file", str(self.raw), "--mgf", str(self.mgf), "--feature-table", str(self.features), "--polarity", "POS", "--match-sources", sources, "--public-msms-libraries", str(self.public), "--literature-ms-evidence", str(self.literature), "--execution-id", "fixture"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads((self.output / "final_pipeline_manifest.json").read_text())

    def test_frozen_worker_runs_only_selected_public_route(self):
        self.literature.unlink()  # Unselected source must not be needed/read.
        manifest = self.execute("public")
        self.assertEqual(manifest["selected_sources"], ["public"])
        self.assertEqual(manifest["match_rows"], 1)
        self.assertFalse(manifest["final_reporting_allowed"])
        self.assertEqual([s["step"] for s in manifest["steps"]], ["feature_ms2_linkage"])
        self.assertFalse((self.output / "04a_candidate_identity_assignment").exists())

    def test_selected_literature_only_does_not_read_public_library(self):
        self.public.unlink()
        manifest = self.execute("literature")
        self.assertEqual(manifest["sources"][0]["kind"], "literature")
        self.assertEqual(manifest["match_rows"], 1)

    def test_both_routes_keep_candidates_and_cache_package_verification(self):
        self.assertEqual(self.execute()["match_rows"], 2)
        record = RunRecord("run", self.request, status="running")
        ReportPackageService().collect(record)
        service = CacheCleanupService(self.root / "runs")
        self.assertGreater(len(service._verify_final_package(self.analysis)), 5)
        manifest_file = Path(record.artifacts["final_output_pipeline_manifest_json"])
        content = json.loads(manifest_file.read_text())
        self.assertFalse(content["exact_identity_confirmed"])

    def test_request_default_is_backward_compatible_and_rejects_no_sources(self):
        payload = dict(self.request.__dict__)
        payload.pop("analysis_profile")
        self.assertEqual(SampleRequest.from_dict(payload).analysis_profile, "full_evidence")
        self.request.ms_match_sources = ""
        self.assertIn("ms_match_sources:select_public_and_or_literature", self.request.validate())

    def test_command_has_no_unselected_online_or_prediction_flags(self):
        config = AppConfig(skill_dir=ROOT / "skill", python_exe=Path(sys.executable), run_root=self.root / "runs", knowledge_base_dir=self.root / "kb", config_path=self.root / "config.json")
        agent = PlantMSAgent(config)
        record = RunRecord("run", self.request)
        agent.pipeline_service.conversion.build_review_msp = mock.Mock()
        command = agent.pipeline_service.build_command(record, self.output)
        self.assertIn(str(SCRIPTS / "run_group_ms_screening.py"), command)
        self.assertNotIn("--pubchem-online", command)
        self.assertNotIn("--literature-online", command)
        self.assertNotIn("--sirius-exe", command)
        self.assertNotIn("--mdmsp", command)
        agent.pipeline_service.conversion.build_review_msp.assert_not_called()

    def test_progress_ignores_different_execution_id(self):
        config = AppConfig(skill_dir=ROOT / "skill", run_root=self.root / "runs", knowledge_base_dir=self.root / "kb", config_path=self.root / "config.json")
        agent = PlantMSAgent(config)
        record = RunRecord("run", self.request)
        record.artifacts["group_execution_id"] = "current"
        self.output.mkdir()
        (self.output / "group_progress.json").write_text(json.dumps({"execution_id": "old", "stage": "group_results", "status": "complete"}))
        seen = set()
        agent.command_service.poll_pipeline_progress(record, seen)
        self.assertEqual(seen, set())

    def test_unknown_metadata_stays_local_without_blocking_general_screening(self):
        config = AppConfig(skill_dir=ROOT / "skill", run_root=self.root / "runs", knowledge_base_dir=self.root / "kb", config_path=self.root / "config.json")
        agent = PlantMSAgent(config)
        record = RunRecord("run", self.request, status="running")
        self.request.plant = "未登记植物"
        from plantms_agent.application import run_preparation_service
        with mock.patch.object(run_preparation_service, "normalize_with_ai") as online:
            self.assertTrue(agent.run_preparation_service.normalize_metadata(record))
        online.assert_not_called()
        self.assertEqual(record.status, "running")
        self.assertEqual(record.request.plant, "未登记植物")

    def test_unconfigured_selected_library_is_blocked_before_conversion(self):
        config = AppConfig(skill_dir=ROOT / "skill", python_exe=Path(sys.executable), run_root=self.root / "runs", knowledge_base_dir=self.root / "empty_kb", config_path=self.root / "config.json")
        agent = PlantMSAgent(config)
        record = RunRecord("run", self.request, status="running")
        from plantms_agent.application import run_preparation_service
        with mock.patch.object(run_preparation_service, "build_environment_report") as external:
            agent.run_preparation_service.validate_environment(record)
        external.assert_not_called()
        self.assertEqual(record.status, "blocked")
        self.assertIn("selected_public_ms_library:not_configured", record.blockers)


class GroupRouteGuiTests(unittest.TestCase):
    def test_route_controls_and_error_preview(self):
        from PySide6.QtWidgets import QApplication
        from plantms_agent import desktop_fluent_app as desktop
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = AppConfig(skill_dir=ROOT / "skill", run_root=root / "runs", knowledge_base_dir=root / "kb", pubchem_cache_db=root / "kb/cache.sqlite", config_path=root / "config.json")
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = desktop.PlantMSFluentApp()
            window.timer.stop()
            try:
                payload = window._payload()
                self.assertEqual(payload["analysis_profile"], "group_ms_match")
                self.assertEqual(payload["ms_match_sources"], "public,literature")
                self.assertEqual(payload["discovery_scope"], "ms_first")
                self.assertEqual(payload["review_checkpoints"], "")
                self.assertEqual(payload["literature_ms1_match_value"], "10")
                self.assertEqual(payload["literature_ms2_match_value"], "0.06")
                window.ms_route_checkboxes["public"].setChecked(False)
                self.assertEqual(window._payload()["ms_match_sources"], "literature")
                window.inputs["analysis_profile"].setCurrentText("完整证据分析（高级）")
                self.assertEqual(window._payload()["analysis_profile"], "full_evidence")
                self.assertTrue(window.inputs["discovery_scope"].isEnabled())
                row = {"screening_status": "group_ms1_two_fragment_screening_only", "candidate_name": "test", "match_source": "public", "ms1_error_ppm": "+3.0000", "ms1_error_da": "+0.0009", "ms2_matched_count": "3", "ms2_error_mean_abs_da": ".0100", "matched_fragments": "100 -> 100.01 (-.01 Da)"}
                self.assertTrue(desktop._result_filter_accepts(row, "实验谱库匹配"))
                self.assertFalse(desktop._result_filter_accepts(row, "论文 MS1+MS2 强匹配"))
                window._render_group_match_detail(row)
                self.assertIn("+3.0000", window.result_spectrum_detail.text())
            finally:
                window.close()
                window._cleanup_executor.shutdown(wait=True)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
