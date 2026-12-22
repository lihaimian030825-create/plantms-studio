from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_targeted_eic_rescue.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0])
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class TargetedEicRescueTests(unittest.TestCase):
    def test_prepare_only_selects_targets_missing_by_mz_and_rt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            targets = root / "targets.csv"
            candidates = root / "candidates.csv"
            out = root / "out"
            write_csv(
                targets,
                [
                    {"target_id": "T1", "compound": "covered", "target_mz": "100", "target_rt_min": "5"},
                    {"target_id": "T2", "compound": "missing", "target_mz": "200", "target_rt_min": "8"},
                ],
            )
            write_csv(candidates, [{"feature_id": "F1", "precursor_mz": "100.0002", "rt_min": "5.05"}])
            subprocess.run(
                [sys.executable, str(SCRIPT), "--mode", "prepare", "--targets", str(targets), "--candidates", str(candidates), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "targeted_eic_rescue_input.csv")
            self.assertEqual([row["target_id"] for row in rows], ["T2"])

    def test_audit_accepts_only_pass_or_review_and_never_claims_unverified_ms2(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rescue = root / "rescue.csv"
            eic = root / "eic.csv"
            backsearch = root / "backsearch.csv"
            out = root / "out"
            write_csv(
                rescue,
                [
                    {"feature_id": "R1", "target_id": "T1", "compound": "pass_ms2", "mz": "100", "expected_rt_min": "5"},
                    {"feature_id": "R2", "target_id": "T2", "compound": "review_no_ms2", "mz": "200", "expected_rt_min": "6"},
                    {"feature_id": "R3", "target_id": "T3", "compound": "failed", "mz": "300", "expected_rt_min": "7"},
                ],
            )
            write_csv(
                eic,
                [
                    {"feature_id": "R1", "eic_status": "eic_extracted", "local_peak_status": "local_peak_pass"},
                    {"feature_id": "R2", "eic_status": "review", "local_peak_status": "local_peak_review"},
                    {"feature_id": "R3", "eic_status": "no_points", "local_peak_status": "no_points"},
                ],
            )
            write_csv(
                backsearch,
                [
                    {"target_id": "T1", "target_backsearch_call": "target_raw_found_diagnostic_ms2_name_unresolved", "best_top_ms2_fragments": "50:10; 60:8; 70:6"},
                    {"target_id": "T2", "target_backsearch_call": "target_not_found_in_rt_window", "best_top_ms2_fragments": ""},
                    {"target_id": "T3", "target_backsearch_call": "target_found_raw_exact", "best_top_ms2_fragments": "10:5; 20:4; 30:3"},
                ],
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--mode", "audit", "--rescue-input", str(rescue), "--eic-audit", str(eic), "--backsearch-audit", str(backsearch), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            accepted = read_csv(out / "targeted_eic_rescue_accepted.csv")
            self.assertEqual({row["feature_id"] for row in accepted}, {"R1", "R2"})
            statuses = {row["feature_id"]: row["same_peak_status"] for row in accepted}
            self.assertEqual(statuses["R1"], "targeted_eic_ms1_ms2_same_peak_review")
            self.assertEqual(statuses["R2"], "targeted_eic_peak_present_ms2_not_linked_review")
            audit = {row["feature_id"]: row for row in read_csv(out / "targeted_eic_rescue_audit.csv")}
            self.assertEqual(audit["R3"]["same_peak_status"], "targeted_eic_rescue_rejected")


if __name__ == "__main__":
    unittest.main()
