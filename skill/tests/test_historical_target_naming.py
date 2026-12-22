from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]


class HistoricalTargetNamingTests(unittest.TestCase):
    def test_unknown_feature_remains_feature_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.csv"
            master.write_text(
                "feature_id,rt_min,precursor_mz,initial_annotation,same_peak_status,peak_evidence_status\n"
                "F1,4.2,301.1,unknown MS2-linked chromatographic feature,"
                "strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            out_dir = root / "review"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "build_human_like_candidate_review.py"),
                    "--master",
                    str(master),
                    "--out-dir",
                    str(out_dir),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "human_like_reviewed_master.csv").open(newline="", encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["human_like_name_level"], "feature_only")
            self.assertEqual(row["human_like_call"], "real_feature_unknown_or_formula_only")

    def test_historical_target_with_current_raw_diagnostic_evidence_stays_family_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.csv"
            master.write_text(
                "feature_id,rt_min,precursor_mz,initial_annotation,refined_compound_name,screening_evidence,same_peak_status,same_peak_reason,feature_ppm,feature_rt_delta_min,diagnostic_fragment_hits,top_ms2_fragments,peak_evidence_status\n"
                "F1,8.20,609.181,hesperidin,hesperidin,manual_target_backsearch:target_raw_found_diagnostic_ms2_name_unresolved,manual_target_backsearch_review,target_raw_found_diagnostic_ms2_name_unresolved,1.2,0.03,301;286,301;286,peak_evidence_pass\n",
                encoding="utf-8",
            )
            out_dir = root / "review"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "build_human_like_candidate_review.py"),
                    "--master",
                    str(master),
                    "--out-dir",
                    str(out_dir),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "human_like_reviewed_master.csv").open(newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["human_like_name_level"], "family_or_isomer")
            self.assertIn("target candidate family", rows[0]["human_like_conservative_name"])
            self.assertEqual(rows[0]["human_like_call"], "review_real_peak_ms2_link_not_strict")
            self.assertIn("historical_target_prior_not_identity_promotion", rows[0]["human_like_limitations"])
            self.assertIn("no_confirmed_identity_without_standard", rows[0]["human_like_limitations"])

    def test_refinement_does_not_promote_literature_target_to_exact_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            same_peak = root / "same_peak.csv"
            lit_audit = root / "target_backsearch_audit.csv"
            peak = root / "peak.csv"
            same_peak.write_text(
                "candidate_peak_id,same_peak_status,candidate_mz,candidate_rt_min,candidate_annotations,top_ms2_fragments\n"
                "F1,strict_ms1_ms2_same_peak_pass,609.181,8.20,hesperidin,301.071;286.040\n",
                encoding="utf-8",
            )
            lit_audit.write_text(
                "compound,target_mz,best_mz,target_rt_min,best_rt_min,target_backsearch_call,diagnostic_hits\n"
                "hesperidin,609.181,609.181,8.20,8.20,target_raw_found_diagnostic_ms2_name_unresolved,301->301.071;286->286.040\n",
                encoding="utf-8",
            )
            peak.write_text(
                "mz,rt_min,peak_evidence_status,peak_evidence_flags,local_signal_to_noise\n"
                "609.181,8.20,peak_evidence_pass,,20\n",
                encoding="utf-8",
            )
            out_dir = root / "refined"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "refine_strict_same_peak_candidates.py"),
                    "--same-peak-audit",
                    str(same_peak),
                    "--literature-target-audit",
                    str(lit_audit),
                    "--peak-evidence",
                    str(peak),
                    "--out-dir",
                    str(out_dir),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "strict_same_peak_70_refined_manuscript_readiness.csv").open(newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["refined_compound_name"], "diagnostic compound class candidate")
            self.assertEqual(rows[0]["name_source"], "diagnostic_class_rule")
            self.assertIn("literature_target_fragments_not_identity_promotion", rows[0]["evidence_flags"])
            self.assertIn("diagnostic_fragments_support_class_not_exact_name", rows[0]["blockers"])
            self.assertIn("literature_prior_not_independent_identity_evidence", rows[0]["blockers"])
            self.assertEqual(rows[0]["manuscript_tier"], "supplementary_class_level_review")

    def test_identity_assignment_reads_auto_route_target_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.csv"
            targets = root / "targets.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status,initial_annotation\n"
                "F1,609.181,301:100;286:50,strict_ms1_ms2_same_peak_pass,peak_review_usable_needs_manual,unknown feature\n",
                encoding="utf-8",
            )
            targets.write_text(
                "target_id,compound,compound_or_family,target_mz,target_diagnostic_fragments,polarity,target_source_layer\n"
                "T1,hesperidin,hesperetin glycoside,609.181,301;286,NEG,historical_senior_visible_target\n",
                encoding="utf-8",
            )
            out_dir = root / "identity"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "build_candidate_identity_assignment.py"),
                    "--master",
                    str(master),
                    "--targets",
                    str(targets),
                    "--polarity",
                    "NEG",
                    "--out-dir",
                    str(out_dir),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "putative_identity_table.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["assigned_conservative_name"], "hesperetin glycoside")
            self.assertEqual(rows[0]["assigned_name_level"], "family_or_isomer_target_supported")
            self.assertEqual(rows[0]["identity_name_independent_of_target_prior"], "no")
            self.assertEqual(rows[0]["identity_exact_name_allowed"], "no")
            self.assertEqual(rows[0]["target_match_level"], "target_multi_fragment_family_support")
            self.assertEqual(rows[0]["target_diagnostic_hits"], "301.0000;286.0000")

    def test_single_target_fragment_never_assigns_exact_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.csv"
            targets = root / "targets.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status,initial_annotation\n"
                "F1,449.108,287:100,strict_ms1_ms2_same_peak_pass,peak_evidence_pass,unknown feature\n",
                encoding="utf-8",
            )
            targets.write_text(
                "target_id,compound,compound_or_family,target_mz,target_diagnostic_fragments,polarity,target_source_layer\n"
                "T1,cyanidin-3-O-glucoside,cyanidin hexoside,449.108,287;213,POS,literature\n",
                encoding="utf-8",
            )
            out_dir = root / "identity"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_DIR / "scripts" / "build_candidate_identity_assignment.py"),
                    "--master", str(master), "--targets", str(targets), "--polarity", "POS", "--out-dir", str(out_dir),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with (out_dir / "putative_identity_table.csv").open(newline="", encoding="utf-8") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["assigned_conservative_name"], "cyanidin hexoside")
            self.assertEqual(row["assigned_name_level"], "class_only_single_fragment")
            self.assertEqual(row["identity_exact_name_allowed"], "no")
            self.assertIn("single_fragment_cannot_support_exact_name", row["identity_blockers"])


if __name__ == "__main__":
    unittest.main()
