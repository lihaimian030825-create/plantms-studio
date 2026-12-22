from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_candidate_mgf_from_features.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class CandidateMgfPerformancePathTests(unittest.TestCase):
    def test_duplicate_candidate_ids_are_written_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidates = root / "candidates.csv"
            features = root / "features.csv"
            out_mgf = root / "out.mgf"
            summary = root / "summary.json"
            write_csv(candidates, [
                {"feature_id": "F1", "precursor_mz": "100", "rt_min": "1", "top_ms2_fragments": "50:10;60:5"},
                {"feature_id": "F1", "precursor_mz": "100", "rt_min": "1", "top_ms2_fragments": "50:10;60:5"},
            ])
            write_csv(features, [{"feature_id": "F1", "precursor_mz": "100", "rt_min": "1", "top_ms2_fragments": "50:10;60:5"}])
            subprocess.run([
                sys.executable, str(SCRIPT), "--features", str(features), "--candidates", str(candidates),
                "--out-mgf", str(out_mgf), "--out-summary", str(summary),
            ], check=True, capture_output=True, text=True)
            result = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(result["unique_candidate_feature_ids"], 1)
            self.assertEqual(result["written_spectra"], 1)
            self.assertEqual(out_mgf.read_text(encoding="utf-8").count("BEGIN IONS"), 1)


if __name__ == "__main__":
    unittest.main()
