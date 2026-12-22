from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "build_peak_first_candidate_universe.py"


class PeakFirstCandidateUniverseTests(unittest.TestCase):
    def test_unknown_linked_peak_is_retained_before_annotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            links = root / "links.csv"
            targets = root / "targets.csv"
            out_dir = root / "out"
            links.write_text(
                "feature_id,rt_min,precursor_mz,mgf_link_status,linked_mgf_fragment_count,"
                "top_ms2_fragments,peak_shape\n"
                "F1,5.0,169.0153,linked_ms2,8,125.0249:100;169.0153:50,pass\n"
                "F2,6.0,250.1234,linked_ms2,6,111.0000:20;222.0000:10,pass\n"
                "F3,7.0,300.1234,no_ms2_link,0,,pass\n",
                encoding="utf-8",
            )
            targets.write_text(
                "compound,target_mz,target_diagnostic_fragments\n"
                "gallic acid,169.0153,125.0249\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--feature-ms2-link-audit",
                    str(links),
                    "--targets",
                    str(targets),
                    "--out-dir",
                    str(out_dir),
                    "--polarity",
                    "NEG",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "feature_first_fresh_initial_screening_candidates.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["feature_id"] for row in rows], ["F1", "F2"])
            self.assertEqual(rows[0]["candidate_annotations"], "gallic acid")
            self.assertEqual(rows[1]["candidate_annotations"], "unknown MS2-linked chromatographic feature")
            self.assertEqual(rows[1]["screening_source"], "peak_first_openms_feature_then_ms2_link_no_rule_deletion")
            summary = json.loads(
                (out_dir / "feature_first_fresh_initial_screening_summary.json").read_text(encoding="utf-8")
            )
            self.assertFalse(summary["rule_based_candidate_deletion"])
            self.assertEqual(summary["counts"]["features_with_linked_ms2"], 2)
            self.assertEqual(summary["counts"]["unknown_ms2_linked_rows"], 1)


if __name__ == "__main__":
    unittest.main()
