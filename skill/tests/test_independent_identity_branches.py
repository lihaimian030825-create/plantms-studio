from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1]
RULE_BRANCH = SKILL / "scripts" / "build_rule_structure_branch.py"
IDENTITY = SKILL / "scripts" / "build_candidate_identity_assignment.py"


def rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class IndependentIdentityBranchTests(unittest.TestCase):
    def test_canopus_class_is_preserved_as_unconfirmed_class_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            master = root / "master.csv"
            sirius = root / "sirius.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,301.035,179:100;151:80;121:50,strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            sirius.write_text(
                "feature_id,sirius_formula,sirius_canopus_class,sirius_canopus_class_probability\n"
                "F1,C15H10O7,Flavonols,0.91\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable, str(IDENTITY), "--master", str(master), "--sirius-formulas", str(sirius),
                    "--polarity", "NEG", "--out-dir", str(out_dir),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            row = rows(out_dir / "putative_identity_table.csv")[0]
            self.assertEqual(row["assigned_conservative_name"], "Flavonols candidate")
            self.assertEqual(row["assigned_name_level"], "in_silico_class_candidate")
            self.assertEqual(row["sirius_canopus_class"], "Flavonols")
            self.assertIn("sirius_canopus_class:+0_unfrozen", row["identity_evidence_score_components"])
            self.assertIn("in_silico_class_requires_experimental_support", row["identity_blockers"])

    def test_rule_branch_ignores_existing_name_and_assigns_class_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            features.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,initial_annotation\n"
                "F1,449.108,287.055:100;213.018:30;137.024:10,cyanidin-3-O-glucoside\n"
                "F2,449.108,287.055:100;213.018:30;137.024:10,wrong literature name\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(RULE_BRANCH), "--features", str(features), "--out-dir", str(out_dir), "--polarity", "POS"],
                check=True,
                capture_output=True,
                text=True,
            )
            result = rows(out_dir / "independent_rule_structure_branch.csv")
            self.assertEqual(result[0]["structure_branch_candidate_class"], result[1]["structure_branch_candidate_class"])
            self.assertIn("cyanidin-related anthocyanin", result[0]["structure_branch_candidate_class"])
            self.assertEqual(result[0]["structure_branch_exact_name_allowed"], "no")

    def test_strong_library_and_rule_agreement_produces_tentative_exact_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            master = root / "master.csv"
            library = root / "library.csv"
            structure = root / "structure.csv"
            policy = root / "policy.json"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,449.108,287.055:100;213.018:30;137.024:10,strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            library.write_text(
                "feature_id,library_compound,cosine,shared_bins\n"
                "F1,Cyanidin-3-O-glucoside,0.96,7\n",
                encoding="utf-8",
            )
            structure.write_text(
                "feature_id,structure_branch_candidate_class,structure_branch_rule_status\n"
                "F1,cyanidin-related anthocyanin,multi_evidence_class_or_isomer_support\n",
                encoding="utf-8",
            )
            policy.write_text(json.dumps({
                "status": "blind_validated_thresholds_frozen",
                "thresholds_frozen": True,
                "exact_name_promotion_enabled": True,
            }), encoding="utf-8")
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable, str(IDENTITY), "--master", str(master), "--library-matches", str(library),
                    "--structure-branch", str(structure), "--polarity", "POS", "--out-dir", str(out_dir),
                    "--identity-release-policy", str(policy),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            row = rows(out_dir / "putative_identity_table.csv")[0]
            self.assertEqual(row["assigned_conservative_name"], "Cyanidin-3-O-glucoside")
            self.assertEqual(row["identity_decision_source"], "experimental_msms_library")
            self.assertEqual(row["identity_exact_name_allowed"], "tentative_only")
            self.assertEqual(row["independent_branch_agreement"], "agree")
            self.assertEqual(row["identity_evidence_confidence"], "high_tentative_annotation")
            self.assertIn("source=experimental_msms_library", row["identity_explanation"])

    def test_default_release_policy_withholds_exact_public_library_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            master = root / "master.csv"
            library = root / "library.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,285.04,151:100;175:80;199:60;217:40;243:20,strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            library.write_text(
                "feature_id,library_compound,formula,cosine,shared_bins,target_decoy_margin\n"
                "F1,Luteolin,C15H10O6,0.96,8,0.50\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(IDENTITY), "--master", str(master), "--library-matches", str(library), "--polarity", "NEG", "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            row = rows(out_dir / "putative_identity_table.csv")[0]
            self.assertEqual(row["assigned_conservative_name"], "C15H10O6 experimental MS/MS structure candidate")
            self.assertEqual(row["identity_exact_name_allowed"], "no")
            self.assertEqual(row["public_library_exact_name_promotion_enabled"], "no")
            self.assertIn("public_library_exact_name_release_gate_blocked", row["identity_blockers"])

    def test_library_structure_conflict_blocks_exact_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            master = root / "master.csv"
            library = root / "library.csv"
            structure = root / "structure.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,449.108,287.055:100;213.018:30;137.024:10,strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            library.write_text("feature_id,library_compound,cosine,shared_bins\nF1,Cyanidin-3-O-glucoside,0.96,7\n", encoding="utf-8")
            structure.write_text(
                "feature_id,structure_branch_candidate_class,structure_branch_rule_status\n"
                "F1,caffeic-acid-related candidate family,multi_evidence_class_or_isomer_support\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [
                    sys.executable, str(IDENTITY), "--master", str(master), "--library-matches", str(library),
                    "--structure-branch", str(structure), "--polarity", "POS", "--out-dir", str(out_dir),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            row = rows(out_dir / "putative_identity_table.csv")[0]
            self.assertEqual(row["independent_branch_agreement"], "conflict")
            self.assertEqual(row["identity_exact_name_allowed"], "no")
            self.assertEqual(row["assigned_name_level"], "conflicting_structure_candidates")
            self.assertIn("library_structure_branch_conflict", row["identity_blockers"])
            self.assertEqual(row["identity_evidence_confidence"], "medium_review_annotation")

    def test_strong_isomeric_library_hit_stays_family_level(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            master = root / "master.csv"
            library = root / "library.csv"
            master.write_text(
                "feature_id,precursor_mz,top_ms2_fragments,same_peak_status,peak_review_status\n"
                "F1,289.071,245:100;203:80;151:60;137:40;109:20,strict_ms1_ms2_same_peak_pass,peak_evidence_pass\n",
                encoding="utf-8",
            )
            library.write_text(
                "feature_id,library_compound,library_conservative_name,library_exact_name_blocked,cosine,shared_bins,target_decoy_margin\n"
                "F1,Catechin,catechin epicatechin family / isomer,yes,0.96,8,0.50\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            subprocess.run(
                [sys.executable, str(IDENTITY), "--master", str(master), "--library-matches", str(library), "--polarity", "NEG", "--out-dir", str(out_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            row = rows(out_dir / "putative_identity_table.csv")[0]
            self.assertEqual(row["assigned_conservative_name"], "catechin epicatechin family / isomer")
            self.assertEqual(row["identity_exact_name_allowed"], "no")
            self.assertEqual(row["assigned_name_level"], "experimental_library_family_or_isomer_candidate")
            self.assertIn("library_ms2_cannot_resolve_isomer", row["identity_blockers"])


if __name__ == "__main__":
    unittest.main()
