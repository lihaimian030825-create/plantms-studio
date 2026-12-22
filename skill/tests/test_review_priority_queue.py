from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "build_review_priority_queue.py"


class ReviewPriorityQueueTests(unittest.TestCase):
    def test_queue_separates_confidence_from_manual_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,identity_evidence_confidence,same_peak_status,"
                "peak_peak_evidence_status,human_like_name_level,manuscript_tier,identity_blockers,identity_decision_source,identity_exact_name_allowed\n"
                "F1,80,high_tentative_annotation,strict_ms1_ms2_same_peak_pass,peak_evidence_pass,"
                "tentative_compound,supplementary_class_level_review,,experimental_msms_library,tentative_only\n"
                "F2,40,medium_review_annotation,strict_ms1_ms2_same_peak_pass,peak_evidence_pass,"
                "family_or_isomer,supplementary_class_level_review,,,\n"
                "F3,10,insufficient_identity_evidence,weak_same_peak_review,review,"
                "family_or_isomer,do_not_report_yet,no_external_identity_support,,\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--candidates", str(source), "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["manual_review_priority"] for row in rows], ["P1", "P2", "P3"])
            self.assertEqual([row["identity_confidence_band"] for row in rows], ["high", "medium", "insufficient"])
            self.assertTrue(all(row["confidence_interpretation"].endswith("not_calibrated_probability") for row in rows))

    def test_selected_class_changes_review_priority_but_not_confidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,same_peak_status,peak_peak_evidence_status,"
                "human_like_name_level,conservative_identification\n"
                "F1,10,weak_same_peak_review,review,family_or_isomer,anthocyanin family\n"
                "F2,10,weak_same_peak_review,review,family_or_isomer,unknown lipid\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--candidates",
                    str(source),
                    "--out-dir",
                    str(out_dir),
                    "--target-classes",
                    "anthocyanins",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                rows = {row["feature_id"]: row for row in csv.DictReader(handle)}
            self.assertEqual(rows["F1"]["manual_review_priority"], "P2")
            self.assertEqual(rows["F1"]["identity_confidence_band"], "insufficient")
            self.assertEqual(rows["F1"]["user_target_class_match"], "yes")
            self.assertEqual(rows["F2"]["manual_review_priority"], "P3")

    def test_reviewable_peak_caps_high_score_at_medium_instead_of_low(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,identity_evidence_confidence,same_peak_status,"
                "peak_peak_evidence_status,human_like_name_level,assigned_conservative_name,identity_decision_source,identity_exact_name_allowed\n"
                "F1,81,high_tentative_annotation,strict_ms1_ms2_same_peak_pass,"
                "usable_but_needs_manual_review,tentative_compound,gallic acid,experimental_msms_library,tentative_only\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--candidates", str(source), "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["identity_confidence_band"], "medium")
            self.assertEqual(row["manual_review_priority"], "P2")

    def test_unknown_feature_is_not_forced_into_p2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,same_peak_status,peak_peak_evidence_status,"
                "human_like_name_level,human_like_conservative_name\n"
                "F1,0,ambiguous_same_peak_review,review_or_demote,feature_only,unknown feature\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--candidates", str(source), "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["identity_confidence_band"], "insufficient")
            self.assertEqual(row["manual_review_priority"], "P3")

    def test_identity_audit_fields_are_preserved_in_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,same_peak_status,peak_peak_evidence_status,"
                "assigned_conservative_name,identity_name_independent_of_target_prior,identity_name_trust_status,"
                "library_candidate_shortlist,library_isomer_status,library_formula_consensus\n"
                "F1,70,strict_ms1_ms2_same_peak_pass,peak_evidence_pass,quercetin family / isomer,yes,"
                "candidate_shortlist_needs_orthogonal_evidence,quercetin;kaempferol,multiple_library_structures_or_isomer_unresolved,C15H10O6\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--candidates", str(source), "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["identity_name_trust_status"], "candidate_shortlist_needs_orthogonal_evidence")
            self.assertEqual(row["library_candidate_shortlist"], "quercetin;kaempferol")
            self.assertEqual(row["library_isomer_status"], "multiple_library_structures_or_isomer_unresolved")

    def test_broad_phenolics_selection_matches_named_phenolic_acids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "candidates.csv"
            source.write_text(
                "feature_id,identity_evidence_score,same_peak_status,peak_peak_evidence_status,"
                "human_like_name_level,assigned_conservative_name\n"
                "F1,41,strict_ms1_ms2_same_peak_pass,usable_but_needs_manual_review,"
                "tentative_compound,ellagic acid\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--candidates",
                    str(source),
                    "--out-dir",
                    str(out_dir),
                    "--target-classes",
                    "phenolics_280",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out_dir / "review_priority_queue.csv").open(encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["user_target_class_match"], "yes")
            self.assertEqual(row["manual_review_priority"], "P1")


if __name__ == "__main__":
    unittest.main()
