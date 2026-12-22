from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class PeakEvidenceLinkClosureTests(unittest.TestCase):
    def test_link_feature_table_to_mgf_builds_same_peak_audit_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feature_csv = root / "features.csv"
            feature_csv.write_text(
                "feature_id,mz,rt_min\n"
                "F1,100.000000,1.00000\n",
                encoding="utf-8",
            )
            mgf = root / "sample_ms2.mgf"
            mgf.write_text(
                "BEGIN IONS\n"
                "TITLE=scan=1\n"
                "PEPMASS=100.000000\n"
                "RTINSECONDS=60\n"
                "SCANS=1\n"
                "50.0 10\n"
                "60.0 20\n"
                "70.0 30\n"
                "80.0 40\n"
                "END IONS\n",
                encoding="utf-8",
            )
            out_dir = root / "link"

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "link_feature_table_to_mgf.py"),
                    "--feature-table",
                    str(feature_csv),
                    "--mgf",
                    str(mgf),
                    "--out-dir",
                    str(out_dir),
                    "--ppm-tolerance",
                    "10",
                    "--rt-tolerance-min",
                    "0.20",
                    "--min-fragments",
                    "3",
                ],
                text=True,
                capture_output=True,
                check=True,
            )

            summary = json.loads(result.stdout)
            rows = read_csv(out_dir / "feature_mgf_ms2_link_audit.csv")
            self.assertEqual(summary["status_counts"]["linked_ms2"], 1)
            self.assertEqual(rows[0]["mgf_link_status"], "linked_ms2")
            self.assertEqual(rows[0]["linked_mgf_fragment_count"], "4")
            self.assertEqual(rows[0]["ms2_position_in_peak"], "near_apex")

    def test_peakview_manual_review_template_becomes_peak_evidence_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            review_csv = root / "peakview_manual_review.csv"
            review_csv.write_text(
                "feature_id,rt_min,precursor_mz,rt_start_min,rt_end_min,peakview_rt_min,"
                "eic_peak_shape,baseline_ok,coelution,blank_peak_visible,ms1_ms2_aligned,ms2_near_apex\n"
                "F1,1.00000,100.000000,0.95000,1.05000,1.01000,"
                "pass,yes,no,no,yes,yes\n",
                encoding="utf-8",
            )
            out_dir = root / "peak_evidence"

            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "audit_feature_peak_evidence.py"),
                    "--feature-table",
                    str(review_csv),
                    "--out-dir",
                    str(out_dir),
                    "--ms2-rt-tolerance-min",
                    "0.20",
                ],
                text=True,
                capture_output=True,
                check=True,
            )

            rows = read_csv(out_dir / "feature_peak_evidence_audit.csv")
            self.assertEqual(rows[0]["peak_evidence_status"], "peak_evidence_pass")
            self.assertEqual(rows[0]["peak_evidence_flags"], "")

    def test_ms2_inside_peak_but_not_near_apex_is_review_not_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feature_csv = root / "features_with_boundaries.csv"
            feature_csv.write_text(
                "feature_id,mz,rt_min,rt_start_min,rt_end_min\n"
                "F1,100.000000,1.00000,0.50000,1.60000\n",
                encoding="utf-8",
            )
            mgf = root / "sample_ms2.mgf"
            mgf.write_text(
                "BEGIN IONS\n"
                "TITLE=scan=9\n"
                "PEPMASS=100.000000\n"
                "RTINSECONDS=78\n"
                "SCANS=9\n"
                "50.0 10\n"
                "60.0 20\n"
                "70.0 30\n"
                "80.0 40\n"
                "END IONS\n",
                encoding="utf-8",
            )
            link_dir = root / "link"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "link_feature_table_to_mgf.py"),
                    "--feature-table",
                    str(feature_csv),
                    "--mgf",
                    str(mgf),
                    "--out-dir",
                    str(link_dir),
                    "--rt-tolerance-min",
                    "0.20",
                ],
                text=True,
                capture_output=True,
                check=True,
            )
            linked = read_csv(link_dir / "feature_mgf_ms2_link_audit.csv")
            self.assertEqual(linked[0]["mgf_link_status"], "weak_ms2_link")
            self.assertEqual(linked[0]["ms2_position_in_peak"], "inside_peak_not_apex")

            same_dir = root / "same"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "audit_candidate_to_feature_same_peak.py"),
                    "--candidates",
                    str(feature_csv),
                    "--feature-ms2-link-audit",
                    str(link_dir / "feature_mgf_ms2_link_audit.csv"),
                    "--out-dir",
                    str(same_dir),
                    "--rt-tolerance-min",
                    "0.50",
                    "--min-fragments",
                    "3",
                ],
                text=True,
                capture_output=True,
                check=True,
            )
            same_rows = read_csv(same_dir / "candidate_to_feature_ms1_ms2_same_peak_audit.csv")
            self.assertEqual(same_rows[0]["same_peak_status"], "weak_same_peak_review")
            self.assertEqual(same_rows[0]["ms2_position_in_peak"], "inside_peak_not_apex")

    def test_peak_evidence_closure_blocks_partial_candidate_coverage(self) -> None:
        from run_final_lcmsms_pipeline import build_peak_evidence_closure

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            peak_evidence = root / "feature_peak_evidence_audit.csv"
            peak_evidence.write_text(
                "feature_id,peak_evidence_status\n"
                "F1,peak_evidence_pass\n",
                encoding="utf-8",
            )
            closure = build_peak_evidence_closure(
                candidate_count=2,
                peak_evidence=peak_evidence,
                eic_summary=None,
                peakview_review=None,
            )
            self.assertIs(closure["candidate_level_peak_evidence_complete"], False)
            self.assertIn("blocked_peak_evidence_does_not_cover_all_candidate_rows", closure["blockers"])

    def test_peakview_screenshot_only_validator_is_complete_candidate_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            screenshot = root / "candidate_xic.png"
            screenshot.write_bytes(b"not-a-real-png-but-nonempty-for-validator")
            out_dir = root / "validated"

            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "validate_peakview_vendor_exports.py"),
                    "--out-dir",
                    str(out_dir),
                    "--raw-wiff",
                    str(root / "sample.wiff"),
                    "--screenshot",
                    str(screenshot),
                ],
                text=True,
                capture_output=True,
                check=True,
            )

            manifest = json.loads((out_dir / "peakview_vendor_export_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "complete_candidate_xic_screenshots_present")
            self.assertEqual(manifest["screenshot_count"], 1)


if __name__ == "__main__":
    unittest.main()
