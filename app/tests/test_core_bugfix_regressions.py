"""Synthetic regression fixtures only: never read or modify sample data."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "skill/scripts"
sys.path.insert(0, str(SCRIPTS))
import link_feature_table_to_mgf as linker
import run_group_ms_screening as group
import build_private_literature_ms_library as private_builder
import scan_local_literature_ms_tables as scanner
import build_literature_ms_evidence_union as union
import match_feature_literature_ms_evidence as advanced_matcher
from plantms_agent.config import AppConfig
from plantms_agent.literature_scanner import LiteratureScanSettings, run_literature_scan
from plantms_agent.application.report_package_service import ReportPackageService
from plantms_agent.application.command_service import CommandService


class CoreBugfixRegressions(unittest.TestCase):
    def args(self, minimum=2):
        return argparse.Namespace(ppm_tolerance=10., mz_abs_tolerance=0.,
                                  rt_tolerance_min=.2, min_fragments=minimum,
                                  min_replicate_cosine=.6)

    def spectrum(self, *, rt=1., peaks=None):
        peaks = peaks or [(100., 100.), (150., 50.)]
        return {"precursor_mz": 300., "rt_min": rt, "scan": "1", "title": "fixture",
                "peaks": peaks, "fragment_count": len(peaks),
                "top_ms2_fragments": ";".join(f"{mz}:{i}" for mz, i in peaks[:50])}

    def feature(self):
        return {"feature_id": "F1", "mz": "300", "rt_min": "1",
                "rt_start_min": ".9", "rt_end_min": "1.1"}

    def reference(self):
        return {"precursor_mz": 300., "fragment_masses": [100., 150.],
                "compound_name": "synthetic", "polarity": "POS", "match_source": "public",
                "reference_file": "fixture.mgf", "reference_sha256": "fixture",
                "reference_id": "fixture", "source_location": "synthetic block"}

    def test_weak_fragments_after_top50_reach_matcher_and_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mgf = root / "fixture.mgf"
            mgf.write_text("BEGIN IONS\nPEPMASS=300\nRTINSECONDS=60\nSCANS=1\n" +
                           "\n".join(f"{200+i} {1000-i}" for i in range(50)) +
                           "\n100 2\n150 1\nEND IONS\n", encoding="utf-8")
            spectra = linker.parse_mgf(mgf)
            row = linker.audit_row(self.feature(), 0, spectra, [300.], self.args())
            table = root / "links.csv"
            linker.write_csv(table, [row])
            rows = group.read_csv(table)
            hits = group.match_rows(rows, [self.reference()], 10, .06, "POS")[0]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["ms2_matched_count"], 2)
            self.assertEqual(hits[0]["ms2_fragment_source"], "all_ms2_fragments")
            self.assertEqual(len(group.masses(hits[0]["all_ms2_fragments"])), 52)
            self.assertEqual(len(group.masses(hits[0]["top_ms2_fragments"])), 50)

    def test_missing_rt_is_never_verified_same_peak(self):
        for missing_feature in (False, True):
            feature = self.feature()
            if missing_feature:
                feature.pop("rt_min")
            spectrum = self.spectrum(rt=1. if missing_feature else None)
            row = linker.audit_row(feature, 0, [spectrum], [300.], self.args())
            self.assertEqual(row["mgf_link_status"], "weak_ms2_link")
            self.assertEqual(row["ms1_ms2_aligned"], "unclear")
            self.assertIn("missing_ms2_rt_or_feature_rt", row["mgf_link_flags"])

    def test_outside_known_peak_cannot_pass_apex_window(self):
        self.assertEqual(linker.classify_ms2_position(1., .95, 1.05, 1.10, .2), "off_peak")
        spectrum = self.spectrum(rt=1.15)
        row = linker.audit_row(self.feature(), 0, [spectrum], [300.], self.args())
        self.assertEqual(row["mgf_link_status"], "no_ms2_link")

    def test_fragment_count_does_not_erase_conflicting_scan_status(self):
        spectra = [self.spectrum(), self.spectrum(peaks=[(200., 100.), (250., 50.)])]
        row = linker.audit_row(self.feature(), 0, spectra, [300., 300.], self.args(minimum=3))
        self.assertEqual(row["mgf_link_status"], "ambiguous_ms2_link")

    def test_nonfinite_or_nonpositive_peaks_are_not_evidence(self):
        for value in ("nan", "inf", "-inf"):
            self.assertIsNone(linker.to_float(value))
        with tempfile.TemporaryDirectory() as temp:
            mgf = Path(temp) / "invalid.mgf"
            mgf.write_text("BEGIN IONS\nPEPMASS=300\n100 0\n150 -1\n200 nan\n250 5\nEND IONS\n")
            self.assertEqual(linker.parse_mgf(mgf)[0]["fragment_count"], 1)

    def test_explicit_empty_full_spectrum_does_not_fall_back_to_preview(self):
        row = {**self.feature(), "mgf_link_status": "linked_ms2",
               "all_ms2_fragments": "", "top_ms2_fragments": "100:1;150:1"}
        self.assertEqual(group.match_rows([row], [self.reference()], 10, .06, "POS")[0], [])

    def test_legacy_preview_is_marked_not_silently_called_complete(self):
        row = {**self.feature(), "mgf_link_status": "linked_ms2", "top_ms2_fragments": "100:1;150:1"}
        hits = group.match_rows([row], [self.reference()], 10, .06, "POS")[0]
        self.assertIn("legacy_top_ms2_only_full_spectrum_unavailable", hits[0]["review_flags"])

    def test_advanced_matcher_prefers_full_spectrum_and_ignores_zero_intensity(self):
        feature = {"precursor_mz": "300", "ion_mode": "POS", "same_peak_status": "strict_ms1_ms2_same_peak_pass",
                   "all_ms2_fragments": "100:2;150:1;200:0;250:-1", "top_ms2_fragments": "200:0;250:-1"}
        evidence = {"precursor_mz": "300", "ion_mode": "POS", "diagnostic_ms2": "100;150",
                    "precursor_precision_class": "high_precision", "source_doi": "10.0000/fixture"}
        result = advanced_matcher.score_match(feature, evidence, precursor_ppm=10.,
                                             precursor_floor_da=.01, fragment_tolerance_da=.06)
        self.assertEqual(result["observed_fragments"], [100., 150.])
        self.assertEqual(len(result["pairs"]), 2)

    def test_scanner_redirects_new_extraction_to_staging_not_active_library(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            active = root / "active"
            active.mkdir()
            manifest_path = active / "library_manifest.json"
            manifest_path.write_text('{"sha256":"fixture"}')
            evidence_path = active / "private_literature_ms_evidence.csv"
            evidence_path.write_text("compound_name,precursor_mz,diagnostic_ms2\nexisting,300,100;150\n")
            before = evidence_path.read_bytes()
            source = root / "supp_table.csv"
            source.write_text("doi,compound_name,precursor_mz,diagnostic_ms2,ion_mode\n10.0000/fixture,fixture,300.0000,100;150,POS\n")
            config = AppConfig(skill_dir=SCRIPTS.parent, tools_dir=root / "tools", run_root=root / "runs",
                               knowledge_base_dir=root / "kb", python_exe=Path(sys.executable),
                               config_path=root / "config.json")
            result = run_literature_scan(LiteratureScanSettings(inputs=(source,), out_dir=active, ai_enabled=False), config)
            self.assertEqual(evidence_path.read_bytes(), before)
            self.assertTrue(manifest_path.is_file())
            self.assertEqual(result.manifest_path.parent.parent, active / "staging")
            payload = json.loads(result.manifest_path.read_text())
            self.assertEqual(payload["publication_status"], "staging_not_published")
            self.assertGreaterEqual(result.accepted_rows_this_run, 1)

    def test_selected_literature_without_snapshot_manifest_is_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "unversioned.csv"
            path.write_text("precursor_mz,fragments\n300,100;150\n")
            with self.assertRaisesRegex(ValueError, "reviewed_literature_library_manifest_missing"):
                group.load_references([], [path])

    def test_published_private_library_cannot_be_overwritten_by_ingestion(self):
        for module in (private_builder, scanner):
            with self.subTest(module=module.__name__), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                active = root / "private_literature_ms_evidence.csv"
                active.write_text("precursor_mz,fragments\n300,100;150\n")
                before = active.read_bytes()
                manifest = {"sha256": hashlib.sha256(before).hexdigest(), "library_version": "fixture"}
                manifest_path = root / "library_manifest.json"
                manifest_path.write_text(json.dumps(manifest))
                manifest_before = manifest_path.read_bytes()
                incoming = root / "input.csv"
                incoming.write_text("doi,compound_name,precursor_mz,diagnostic_ms2\n10.0000/synthetic,fixture,300.0000,100;150\n")
                with mock.patch.object(sys, "argv", [module.__name__, "--inputs", str(incoming), "--out-dir", str(root)]):
                    with self.assertRaisesRegex(SystemExit, "blocked_published_library_requires_staging_output"):
                        module.main()
                self.assertEqual(active.read_bytes(), before)
                self.assertEqual(manifest_path.read_bytes(), manifest_before)

    def test_union_checks_private_snapshot_instead_of_trusting_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundled = root / "bundled" / "b.csv"
            bundled.parent.mkdir()
            bundled.write_text("compound_name,precursor_mz,fragments\nfixture,300,100;150\n")
            private = root / "private" / "p.csv"
            private.parent.mkdir()
            private.write_text("compound_name,precursor_mz,fragments,distribution_scope,bundled_distribution_allowed\nfixture2,400,100;150,user_private_local_only,false\n")
            (private.parent / "library_manifest.json").write_text(json.dumps({"sha256": "wrong"}))
            with mock.patch.object(sys, "argv", ["union", "--bundled", str(bundled), "--private", str(private), "--out-dir", str(root / "out")]):
                with self.assertRaisesRegex(ValueError, "reviewed_literature_library_hash_mismatch"):
                    union.main()

    def test_group_export_never_marks_failed_gates_complete(self):
        for overrides in ({"group_screening_complete": False}, {"landing_blockers": ["fixture_block"]},
                          {"exact_identity_confirmed": True}, {"final_reporting_allowed": True}):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                pipeline = root / "group_ms_pipeline_v1"
                (pipeline / "08b_review_priority_queue").mkdir(parents=True)
                manifest = {"status": "complete_group_ms_screening", "group_screening_complete": True,
                            "final_reporting_allowed": False, "exact_identity_confirmed": False,
                            "landing_blockers": [], "postflight_blockers": [], **overrides}
                (pipeline / "final_pipeline_manifest.json").write_text(json.dumps(manifest))
                for name in ("group_ms_matches.csv", "final_master_evidence_table.csv",
                             "08b_review_priority_queue/review_priority_queue.csv", "unmatched_or_unusable_features.csv"):
                    (pipeline / name).write_text("feature_id\nF1\n")
                record = SimpleNamespace(request=SimpleNamespace(analysis_profile="group_ms_match"),
                                         artifacts={}, status="running", blockers=[])
                ReportPackageService().collect_group_screening(record, root)
                self.assertFalse((root / "final_outputs/final_output_index.json").exists())

    def test_group_progress_updates_when_stage_same_but_message_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "group_ms_pipeline_v1/group_progress.json"
            path.parent.mkdir()
            runtime = mock.Mock()
            service = CommandService(runtime, mock.Mock())
            record = SimpleNamespace(request=SimpleNamespace(analysis_dir=str(root), analysis_profile="group_ms_match"),
                                     artifacts={"group_execution_id": "fixture"})
            seen = set()
            for message in ("reading", "100/500", "100/500", "200/500"):
                path.write_text(json.dumps({"execution_id": "fixture", "stage": "feature_detection",
                                            "status": "running", "message": message}))
                service.poll_pipeline_progress(record, seen)
            self.assertEqual(runtime.emit_event.call_count, 3)

    def test_scanner_ui_distinguishes_extraction_from_published_library(self):
        from PySide6.QtWidgets import QApplication
        from plantms_agent.literature_scanner_app import LiteratureScannerWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            window = LiteratureScannerWindow(AppConfig(skill_dir=SCRIPTS.parent,
                                                      knowledge_base_dir=root / "kb", config_path=root / "config.json"))
            try:
                result = SimpleNamespace(manifest_path=root / "staging/batch/literature_sidecar_manifest.json",
                                         file_rows=[], accepted_rows_this_run=1, rejected_rows_this_run=0,
                                         total_private_evidence_rows=1, import_run_id="fixture", status="complete_fixture",
                                         model_status="not_used", snippets_sent=0, cache_hits=0, distinct_dois=1,
                                         quality_status="synthetic")
                window._on_finished(result)
                self.assertIn("非正式库新增", window.summary.text())
                self.assertIn("尚未发布", window.detail.text())
                with mock.patch("plantms_agent.literature_scanner_app.os.startfile", create=True) as opener:
                    window._open_output()
                opener.assert_called_once_with(str(result.manifest_path.parent))
                self.assertEqual(window.out_dir, (root / "kb/private_literature_ms_library").resolve())
            finally:
                window.close()

    def test_multiline_csv_does_not_inflate_progress_total(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "rows.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerows([["id", "note"], ["F1", "first\nsecond"], ["F2", "third"]])
            self.assertEqual(CommandService(mock.Mock(), mock.Mock()).count_csv_rows_fast(path), 2)

    def test_malformed_group_progress_cannot_terminate_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "group_ms_pipeline_v1/group_progress.json"
            path.parent.mkdir()
            service = CommandService(mock.Mock(), mock.Mock())
            record = SimpleNamespace(request=SimpleNamespace(analysis_dir=str(root), analysis_profile="group_ms_match"),
                                     artifacts={"group_execution_id": "fixture"})
            for value in ([], None, "fixture", 1):
                path.write_text(json.dumps(value))
                service.poll_pipeline_progress(record, set())

    def test_link_export_rounding_cannot_promote_ms1_outside_tolerance(self):
        feature = self.feature()
        feature["mz"] = "300.00300004"  # Just outside 10 ppm relative to 300.
        spectrum = self.spectrum()
        spectrum["precursor_mz"] = float(feature["mz"])
        row = linker.audit_row(feature, 0, [spectrum], [spectrum["precursor_mz"]], self.args())
        self.assertEqual(group.match_rows([row], [self.reference()], 10, .06, "POS")[0], [])


if __name__ == "__main__":
    unittest.main()
