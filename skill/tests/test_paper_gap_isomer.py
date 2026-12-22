from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

from audit_dual_conversion import evaluate  # noqa: E402
from run_final_lcmsms_pipeline import FINAL_MASTER_REQUIRED_FIELDS, publish_final_master  # noqa: E402


class PaperGapIsomerTests(unittest.TestCase):
    def test_mgf_ms2_rt_subset_does_not_trigger_range_warning(self) -> None:
        mzml = {
            "exists": True,
            "size_bytes": 2000,
            "parse_error": None,
            "ms1_count": 10,
            "ms2_count": 2,
            "ms2_missing_precursor_mz_ratio": 0.0,
            "polarity_interpretation": "NEG",
            "rt_min": 0.5,
            "rt_max": 4.5,
            "tic_points": 12,
            "_ms2_precursor_mz_values": [353.087, 609.146],
        }
        mgf = {
            "exists": True,
            "size_bytes": 2000,
            "parse_error": None,
            "spectra_total": 2,
            "rt_min": 2.0,
            "rt_max": 4.0,
            "missing_pepmass_ratio": 0.0,
            "spectra_with_invalid_pepmass": 0,
            "missing_rt_ratio": 0.0,
            "empty_spectra_ratio": 0.0,
            "low_fragment_3_ratio": 0.0,
            "spectra_with_pepmass": 2,
            "_pepmass_mz_values": [353.087, 609.146],
        }
        result = evaluate(mzml, mgf)
        self.assertTrue(result["mgf_rt_within_mzml_range"])
        self.assertNotIn("mgf_rt_outside_mzml_range", result["flags"])

    def test_unresolved_literature_call_sets_isomer_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "candidates.csv"
            candidates.write_text(
                "candidate_peak_id,refined_compound_name,original_annotation,literature_call,manuscript_tier\n"
                "F1,target_1,rutin,target_raw_found_diagnostic_ms2_name_unresolved,high_priority_manual_or_peakview_review\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "build_paper_gap_audit.py"),
                    "--candidates",
                    str(candidates),
                    "--out-dir",
                    str(out_dir),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "paper_gap_audit.csv").open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["isomer_unresolved"], "1")
            self.assertIn("isomer_unresolved", row["paper_gap_summary"])

    def test_final_master_is_published_from_post_review_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "human_like_reviewed_master.csv"
            destination = root / "final_master_evidence_table.csv"
            row = {field: "value" for field in FINAL_MASTER_REQUIRED_FIELDS}
            row["feature_id"] = "F1"
            row["isomer_unresolved"] = "1"
            with source.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)
            destination.write_text("feature_id\nSTALE\n", encoding="utf-8")

            published = publish_final_master(source, destination)

            self.assertEqual(published[0]["feature_id"], "F1")
            with destination.open(encoding="utf-8-sig", newline="") as handle:
                final_row = next(csv.DictReader(handle))
            self.assertEqual(final_row["feature_id"], "F1")
            self.assertEqual(final_row["isomer_unresolved"], "1")

    def test_final_master_publish_rejects_incomplete_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "human_like_reviewed_master.csv"
            source.write_text("feature_id\nF1\n", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "blocked_final_master_schema_missing"):
                publish_final_master(source, root / "final_master_evidence_table.csv")


if __name__ == "__main__":
    unittest.main()
