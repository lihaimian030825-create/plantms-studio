from __future__ import annotations

import csv
import importlib.util
import json
import pickle
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


peak_module = load("extract_openms_feature_table")
link_module = load("link_feature_table_to_mgf")


class PeakShapeAndLinkageHardeningTests(unittest.TestCase):
    class FakeFeature:
        def __init__(self, mz: float, rt: float) -> None:
            self.mz = mz
            self.rt = rt

        def getMZ(self) -> float:
            return self.mz

        def getRT(self) -> float:
            return self.rt

    def test_eic_trace_scores_real_peak_and_rejects_flat_trace(self) -> None:
        peak = peak_module.score_eic_trace(
            list(range(11)),
            [0, 1, 5, 20, 50, 100, 50, 20, 5, 1, 0],
            5.0,
            min_points=5,
            min_snr=3.0,
        )
        self.assertEqual(peak["status"], "pass")
        self.assertGreaterEqual(peak["points_above_10pct"], 5)
        flat = peak_module.score_eic_trace([0, 1, 2], [0, 0, 0], 1.0, min_points=3, min_snr=3.0)
        self.assertEqual(flat["status"], "fail")
        self.assertIn("flat_or_noise_only", flat["flags"])

    def test_repeated_ms2_similarity_and_isolation_window(self) -> None:
        left = [(100.0, 100.0), (150.0, 25.0), (200.0, 9.0)]
        self.assertAlmostEqual(link_module.spectrum_cosine(left, left), 1.0, places=6)
        self.assertEqual(link_module.spectrum_cosine(left, [(300.0, 100.0)]), 0.0)
        status, width = link_module.isolation_window_status(
            {"isolation_target_mz": 500.0, "isolation_lower_offset": 0.5, "isolation_upper_offset": 0.5},
            500.2,
        )
        self.assertEqual(status, "covers_feature")
        self.assertAlmostEqual(width, 1.0)

    def test_high_recall_neighbor_index_matches_only_nearby_features(self) -> None:
        existing = self.FakeFeature(500.0000, 300.0)
        index = peak_module.build_feature_neighbor_index([existing])
        self.assertTrue(
            peak_module.indexed_same_feature_exists(
                self.FakeFeature(500.0040, 305.0), index, ppm=20.0, rt_tolerance_seconds=6.0
            )
        )
        self.assertFalse(
            peak_module.indexed_same_feature_exists(
                self.FakeFeature(500.0040, 307.0), index, ppm=20.0, rt_tolerance_seconds=6.0
            )
        )
        self.assertFalse(
            peak_module.indexed_same_feature_exists(
                self.FakeFeature(500.0201, 300.0), index, ppm=20.0, rt_tolerance_seconds=6.0
            )
        )

    def test_one_ms2_scan_cannot_strictly_name_multiple_features(self) -> None:
        rows = [
            {"feature_id": "F1", "ms2_scan_id": "42", "mgf_link_flags": "", "mgf_link_status": "linked_ms2", "ms1_ms2_aligned": "yes"},
            {"feature_id": "F2", "ms2_scan_id": "42", "mgf_link_flags": "", "mgf_link_status": "linked_ms2", "ms1_ms2_aligned": "yes"},
        ]
        self.assertEqual(link_module.mark_shared_scan_ambiguity(rows), 1)
        self.assertTrue(all(row["mgf_link_status"] == "ambiguous_ms2_link" for row in rows))
        self.assertTrue(all("same_ms2_scan_linked_to_multiple_features" in row["mgf_link_flags"] for row in rows))

    def test_eic_metrics_cover_all_features_while_images_are_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mzml = root / "sample.mzML"
            mzml.write_text("cache-backed fixture", encoding="utf-8")
            features = root / "features.csv"
            features.write_text(
                "feature_id,precursor_mz,rt_min\nF1,100.0,1.0\nF2,200.0,1.0\n",
                encoding="utf-8",
            )
            scans = []
            for index, intensity in enumerate([1.0, 10.0, 100.0, 10.0, 1.0]):
                scans.append(
                    {
                        "rt_min": 0.8 + index * 0.1,
                        "mz_values": [100.0, 200.0],
                        "intensity_values": [intensity, intensity * 0.5],
                    }
                )
            cache = root / "ms1.pkl"
            stat = mzml.stat()
            with cache.open("wb") as handle:
                pickle.dump(
                    {
                        "mzml": str(mzml),
                        "mzml_size": stat.st_size,
                        "mzml_mtime": stat.st_mtime,
                        "scans": scans,
                    },
                    handle,
                )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "extract_eic_peak_images.py"),
                    "--mzml",
                    str(mzml),
                    "--features",
                    str(features),
                    "--out-dir",
                    str(out_dir),
                    "--ms1-index-cache",
                    str(cache),
                    "--max-features",
                    "0",
                    "--max-images",
                    "1",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "eic_peak_image_audit.csv").open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            summary = json.loads((out_dir / "eic_peak_image_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["eic_image_status"], "image_written")
            self.assertEqual(rows[1]["eic_image_status"], "not_rendered_bounded")
            self.assertEqual(rows[1]["eic_image"], "")
            self.assertEqual(summary["features_processed"], 2)
            self.assertEqual(summary["images_written"], 1)


if __name__ == "__main__":
    unittest.main()
