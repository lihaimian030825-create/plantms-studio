from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "devtools" / "build_manual_target_accuracy_benchmark.py"
sys.path.insert(0, str(ROOT / "skill" / "scripts"))

from annotation_name_utils import family_key  # noqa: E402


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class ManualTargetAccuracyBenchmarkTests(unittest.TestCase):
    def test_family_normalization_keeps_exact_and_family_levels_separate(self) -> None:
        self.assertEqual(family_key("Pedunculagin I"), family_key("ellagitannin / hydrolyzable tannin family"))
        self.assertEqual(family_key("Caffeoyl glucose"), family_key("caffeoyl glycoside / conjugate family"))
        self.assertEqual(family_key("coumaroylglucose"), family_key("coumaroyl glycoside / conjugate family"))
        self.assertNotEqual(family_key("Pedunculagin I"), family_key("quercetin glycoside family"))

    def test_blind_name_metric_rejects_inherited_manual_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            targets = root / "targets.csv"
            features = root / "features.csv"
            links = root / "links.csv"
            backsearch = root / "backsearch.csv"
            master = root / "master.csv"
            blind = root / "blind.csv"
            out = root / "out"
            write_csv(targets, [{"compound": "Rutin", "target_mz": "609.146", "target_rt_min": "5", "diagnostic_ms2": "301.035"}])
            write_csv(features, [{"feature_id": "F1", "precursor_mz": "609.146", "rt_min": "5", "peak_shape": "pass"}])
            write_csv(links, [{"feature_id": "F1", "mgf_link_status": "linked_ms2", "ms1_ms2_aligned": "yes", "top_ms2_fragments": "301.035:100"}])
            write_csv(backsearch, [{"compound": "Rutin", "target_mz": "609.146", "target_rt_min": "5", "target_backsearch_call": "target_raw_found_diagnostic_ms2_name_unresolved"}])
            write_csv(master, [{"feature_id": "F1", "human_like_conservative_name": "Rutin", "assigned_conservative_name": "Rutin"}])
            write_csv(blind, [{
                "feature_id": "F1",
                "human_like_conservative_name": "Rutin",
                "assigned_conservative_name": "Rutin",
                "identity_name_independent_of_target_prior": "no",
            }])
            subprocess.run([
                sys.executable, str(SCRIPT), "--targets", str(targets), "--openms-features", str(features),
                "--feature-ms2-link-audit", str(links), "--target-backsearch-audit", str(backsearch),
                "--final-master", str(master), "--blind-candidates", str(blind), "--out-dir", str(out),
            ], check=True, capture_output=True, text=True)
            summary = json.loads((out / "manual_target_accuracy_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["independent_exact_name_match"], 0)
            self.assertEqual(summary["independent_family_match"], 0)

    def test_separates_strict_recovery_from_targeted_eic_rescue(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            targets = root / "targets.csv"
            features = root / "features.csv"
            links = root / "links.csv"
            backsearch = root / "backsearch.csv"
            rescue = root / "rescue.csv"
            master = root / "master.csv"
            false_negative = root / "false_negative.csv"
            out = root / "out"
            write_csv(targets, [
                {"compound": "Rutin", "target_precursor_mz": "609.146", "target_rt_min": "5", "diagnostic_ms2": "301.035"},
                {"compound": "Citric acid", "target_precursor_mz": "191.019", "target_rt_min": "2", "diagnostic_ms2": "111.008"},
            ])
            write_csv(features, [{"feature_id": "F1", "precursor_mz": "609.1462", "rt_min": "5.05", "peak_shape": "pass", "feature_detection_pass": "standard_pass"}])
            write_csv(links, [{"feature_id": "F1", "mgf_link_status": "linked_ms2", "ms1_ms2_aligned": "yes", "top_ms2_fragments": "301.0349:100;179.0:20"}])
            write_csv(backsearch, [
                {"compound": "Rutin", "target_mz": "609.146", "target_rt_min": "5", "target_backsearch_call": "target_raw_found_diagnostic_ms2_name_unresolved"},
                {"compound": "Citric acid", "target_mz": "191.019", "target_rt_min": "2", "target_backsearch_call": "target_raw_found_diagnostic_ms2_name_unresolved"},
            ])
            write_csv(rescue, [{"compound": "Citric acid", "mz": "191.019", "expected_rt_min": "2", "same_peak_status": "targeted_eic_ms1_ms2_same_peak_review", "eic_local_peak_status": "local_peak_pass"}])
            write_csv(master, [{"feature_id": "F1", "assigned_conservative_name": "Rutin", "missing_standard": "1", "missing_blank_qc": "1", "missing_dad_pda": "1", "missing_vendor_xic": "1", "isomer_unresolved": "0"}])
            write_csv(false_negative, [{"compound": "Rutin", "target_mz": "609.146", "target_rt_min": "5", "final_manual_coverage_call": "manual_target_present_in_final_master"}])
            subprocess.run([
                sys.executable, str(SCRIPT), "--targets", str(targets), "--openms-features", str(features),
                "--feature-ms2-link-audit", str(links), "--target-backsearch-audit", str(backsearch),
                "--targeted-eic-rescue-audit", str(rescue), "--final-master", str(master),
                "--manual-false-negative-audit", str(false_negative), "--out-dir", str(out),
            ], check=True, capture_output=True, text=True)
            summary = json.loads((out / "manual_target_accuracy_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["targets_total"], 2)
            self.assertEqual(summary["strict_recovery_with_diagnostic"], 1)
            self.assertEqual(summary["targeted_eic_rescue"], 1)
            self.assertEqual(summary["independent_exact_name_match"], 1)
            self.assertEqual(summary["mgf_only_false_positive"], 0)


if __name__ == "__main__":
    unittest.main()
