from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "match_feature_literature_ms_evidence.py"
SPEC = importlib.util.spec_from_file_location("match_feature_literature_ms_evidence", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class FeatureLiteratureMatchTests(unittest.TestCase):
    @staticmethod
    def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
        if path.name == 'evidence.csv':
            rows = [{**row, 'screening_eligible': 'true', 'evidence_review_status': 'source_checked_screening', 'precursor_mass_role': 'explicit_observed_column', 'fragment_semantics': 'product_ion_column', 'source_id': row.get('source_id', 'synthetic'), 'doi': row.get('source_doi', row.get('doi', '10.0000/fixture')), 'source_location': row.get('source_location', 'synthetic row'), 'xml_sha256': 'synthetic', 'library_version': 'synthetic_test', 'review_record_sha256': 'synthetic'} for row in rows]
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        if path.name == 'evidence.csv':
            # Reviewed fixtures obey the same snapshot contract as runtime data.
            (path.parent / 'library_manifest.json').write_text(json.dumps({
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'library_version': 'synthetic_test',
            }), encoding='utf-8')

    def test_matches_precursor_polarity_and_multiple_fragments(self) -> None:
        feature = {
            "precursor_mz": "463.0878",
            "ion_mode": "NEG",
            "top_ms2_fragments": "301.0349;300.0270;271.0240",
            "same_peak_status": "strict_ms1_ms2_same_peak_pass",
            "assigned_conservative_name": "quercetin hexoside isomer",
        }
        evidence = {
            "precursor_mz": "463.088",
            "precursor_precision_class": "high_precision",
            "precursor_decimal_places": "3",
            "precursor_cell_raw": "463.088",
            "ion_mode": "NEG",
            "diagnostic_ms2": "301;300;271",
            "conservative_name": "quercetin hexoside isomer",
            "source_doi": "10.1021/jf304604v",
        }
        match = MODULE.score_match(
            feature,
            evidence,
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "strong_literature_ms_match")
        self.assertTrue(match["strict_precursor_pass"])
        self.assertEqual(len(match["pairs"]), 3)
        self.assertEqual(match["name_relation"], "agreement")

    def test_absolute_da_floor_cannot_promote_outside_strict_ppm(self) -> None:
        match = MODULE.score_match(
            {
                "precursor_mz": "100.005",
                "ion_mode": "NEG",
                "top_ms2_fragments": "75;50",
                "same_peak_status": "strict_ms1_ms2_same_peak_pass",
            },
            {
                "precursor_mz": "100.000",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "75;50",
                "source_doi": "10.1000/floor-rescue",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.01,
        )
        self.assertIsNotNone(match)
        self.assertFalse(match["strict_precursor_pass"])
        self.assertEqual(match["status"], "literature_ms1_floor_rescue_review")

    def test_mz_intensity_pairs_do_not_treat_intensity_as_fragment_mass(self) -> None:
        feature = {
            "precursor_mz": "178.9581",
            "ion_mode": "NEG",
            "top_ms2_fragments": "134.9669:41.1942;78.9772:18.8318;62.9835:9.8100",
            "same_peak_status": "strict_ms1_ms2_same_peak_pass",
        }
        evidence = {
            "precursor_mz": "178.9581",
            "precursor_precision_class": "high_precision",
            "ion_mode": "NEG",
            "diagnostic_ms2": "41.1942;134.9669",
            "source_doi": "10.1000/paired-peaks",
        }
        match = MODULE.score_match(
            feature,
            evidence,
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.01,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["observed_fragments"], [134.9669, 78.9772, 62.9835])
        self.assertEqual(match["pairs"], [(134.9669, 134.9669)])

    def test_rejects_polarity_conflict(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "POS", "top_ms2_fragments": "301", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {"precursor_mz": "463.088", "ion_mode": "NEG", "diagnostic_ms2": "301"},
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNone(match)

    def test_missing_reference_polarity_is_review_only(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "high_precision",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/no-polarity",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "literature_ms_match_polarity_unreported_review")

    def test_reference_adduct_supplies_polarity(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "high_precision",
                "adduct": "[M-H]-",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/adduct-polarity",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "strong_literature_ms_match")

    def test_precursor_only_match_is_not_ms_evidence(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "151;179", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;300;271",
                "source_doi": "10.1000/example",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["pairs"], [])
        self.assertEqual(match["status"], "literature_precursor_only_match")

    def test_medium_precision_multiple_fragments_is_review_only(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "medium_precision_review",
                "precursor_decimal_places": "2",
                "precursor_cell_raw": "463.09",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/medium",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "literature_ms_match_medium_precision_review")
        self.assertEqual(match["precision"]["gate"], "review_only")

    def test_low_precision_multiple_fragments_is_screening_only(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.0", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.000000",
                "precursor_precision_class": "low_precision_screening_only",
                "precursor_decimal_places": "0",
                "precursor_cell_raw": "463",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/low",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "literature_ms_match_low_precision_screening_only")
        self.assertEqual(match["precision"]["gate"], "review_only")

    def test_unknown_precision_is_review_only_without_guessing_formatted_mz(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088000",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/unknown",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "literature_ms_match_precision_unknown_review")
        self.assertEqual(match["precision"]["class"], "unknown_precision_review")

    def test_existing_curated_requires_explicit_precision_verification(self) -> None:
        common = {
            "precursor_mz": "463.088000",
            "source_type": "existing_curated",
            "ion_mode": "NEG",
            "diagnostic_ms2": "301;271",
            "source_doi": "10.1000/curated",
        }
        feature = {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"}
        unverified = MODULE.score_match(
            feature,
            common,
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        verified = MODULE.score_match(
            feature,
            {**common, "precursor_precision_verified": "true"},
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(unverified)
        self.assertIsNotNone(verified)
        self.assertEqual(unverified["status"], "literature_ms_match_precision_unknown_review")
        self.assertEqual(verified["status"], "strong_literature_ms_match")
        self.assertEqual(
            verified["precision"]["basis"],
            "existing_curated_explicit_precision_verification",
        )

    def test_current_harvester_precision_field_aliases_are_preserved(self) -> None:
        match = MODULE.score_match(
            {"precursor_mz": "463.088", "ion_mode": "NEG", "top_ms2_fragments": "301;271", "same_peak_status": "strict_ms1_ms2_same_peak_pass"},
            {
                "precursor_mz": "463.088",
                "precursor_precision_status": "high_precision",
                "precursor_original_decimal_places": "3",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/schema4-alias",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "strong_literature_ms_match")
        self.assertEqual(match["precision"]["class"], "high_precision")
        self.assertEqual(match["precision"]["decimal_places"], "3")

    def test_rejects_feature_without_strict_same_peak_link(self) -> None:
        match = MODULE.score_match(
            {
                "precursor_mz": "463.088",
                "ion_mode": "NEG",
                "top_ms2_fragments": "301;271",
                "same_peak_status": "weak_same_peak_review",
            },
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271",
                "source_doi": "10.1000/not-same-peak",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNone(match)

    def test_low_fragment_coverage_cannot_be_strong_literature_match(self) -> None:
        match = MODULE.score_match(
            {
                "precursor_mz": "463.088",
                "ion_mode": "NEG",
                "top_ms2_fragments": "301;271",
                "same_peak_status": "strict_ms1_ms2_same_peak_pass",
            },
            {
                "precursor_mz": "463.088",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301;271;255;243;227",
                "source_doi": "10.1000/low-coverage",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.5,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "partial_literature_ms_match")
        self.assertEqual(len(match["pairs"]), 2)

    def test_leading_three_ms1_and_ms2_are_screening_only(self) -> None:
        match = MODULE.score_match(
            {
                "precursor_mz": "609.946",
                "ion_mode": "NEG",
                "top_ms2_fragments": "301.987;271.999;179.200",
                "same_peak_status": "strict_ms1_ms2_same_peak_pass",
                "assigned_conservative_name": "independent flavonoid family",
            },
            {
                "precursor_mz": "609.101",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301.123;271.111;151.200",
                "conservative_name": "Rutin",
                "source_doi": "10.1000/leading-three",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.06,
            ms1_match_mode="leading_three",
            ms2_match_mode="leading_three",
        )
        self.assertIsNotNone(match)
        self.assertFalse(match["strict_precursor_pass"])
        self.assertEqual(len(match["pairs"]), 2)
        self.assertEqual(match["status"], "custom_threshold_literature_screening_only")
        self.assertTrue(match["custom_match_mode"])

    def test_decimal_places_use_half_up_and_remain_screening_only(self) -> None:
        self.assertTrue(
            MODULE.values_match_by_mode(
                463.084,
                463.083,
                mode="decimal_places",
                tolerance_da=0.0,
                decimal_places=2,
            )
        )
        self.assertFalse(
            MODULE.values_match_by_mode(
                463.085,
                463.084,
                mode="decimal_places",
                tolerance_da=0.0,
                decimal_places=2,
            )
        )
        match = MODULE.score_match(
            {
                "precursor_mz": "463.084",
                "ion_mode": "NEG",
                "top_ms2_fragments": "301.044;271.034",
                "same_peak_status": "strict_ms1_ms2_same_peak_pass",
            },
            {
                "precursor_mz": "463.083",
                "precursor_precision_class": "high_precision",
                "ion_mode": "NEG",
                "diagnostic_ms2": "301.043;271.033",
                "source_doi": "10.1000/decimal-screening",
            },
            precursor_ppm=10.0,
            precursor_floor_da=0.01,
            fragment_tolerance_da=0.06,
            ms1_match_mode="decimal_places",
            ms1_decimal_places=2,
            ms2_match_mode="decimal_places",
            ms2_decimal_places=2,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["status"], "custom_threshold_literature_screening_only")

    def test_cli_excludes_precursor_only_and_preserves_source_location(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            evidence = root / "evidence.csv"
            out = root / "out"
            self.write_csv(features, [{
                "feature_id": "F1",
                "precursor_mz": "463.088",
                "ion_mode": "NEG",
                "top_ms2_fragments": "301;271",
                "same_peak_status": "strict_ms1_ms2_same_peak_pass",
                "assigned_conservative_name": "quercetin hexoside isomer",
            }])
            self.write_csv(evidence, [
                {
                    "source_id": "S1",
                    "source_doi": "10.1000/usable",
                    "article_title": "Usable table",
                    "conservative_name": "quercetin hexoside isomer",
                    "precursor_mz": "463.088",
                    "precursor_precision_class": "high_precision",
                    "precursor_decimal_places": "3",
                    "precursor_cell_raw": "463.088",
                    "ion_mode": "NEG",
                    "diagnostic_ms2": "301;271",
                    "source_location": "T1:row_2",
                    "fulltext_url": "https://example.test/full.xml",
                    "distribution_scope": "user_private_local_only",
                    "bundled_distribution_allowed": "false",
                },
                {
                    "source_id": "S2",
                    "source_doi": "10.1000/precursor-only",
                    "article_title": "No shared fragments",
                    "conservative_name": "other candidate",
                    "precursor_mz": "463.088",
                    "precursor_precision_class": "low_precision_screening_only",
                    "precursor_decimal_places": "0",
                    "precursor_cell_raw": "463",
                    "ion_mode": "NEG",
                    "diagnostic_ms2": "151;179",
                    "source_location": "T2:row_3",
                    "fulltext_url": "https://example.test/other.xml",
                },
            ])
            argv = [
                str(SCRIPT), "--features", str(features), "--literature-evidence", str(evidence),
                "--out-dir", str(out),
            ]
            with mock.patch.object(sys, "argv", argv):
                self.assertEqual(MODULE.main(), 0)
            with (out / "feature_literature_ms_matches.csv").open(
                newline="", encoding="utf-8-sig"
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["doi"], "10.1000/usable")
            self.assertEqual(rows[0]["source_location"], "T1:row_2")
            self.assertEqual(rows[0]["title"], "Usable table")
            self.assertEqual(rows[0]["distribution_scope"], "user_private_local_only")
            self.assertEqual(rows[0]["bundled_distribution_allowed"], "false")
            self.assertEqual(rows[0]["literature_precursor_precision_class"], "high_precision")
            self.assertEqual(rows[0]["literature_precursor_decimal_places"], "3")
            self.assertEqual(rows[0]["literature_precursor_cell_raw"], "463.088")
            self.assertEqual(rows[0]["literature_precursor_precision_gate"], "strong_partial_allowed")
            self.assertEqual(rows[0]["literature_precursor_strict_ppm_pass"], "true")
            summary = json.loads(
                (out / "feature_literature_ms_match_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["precursor_only_candidates_excluded"], 1)
            self.assertEqual(summary["literature_evidence_precision_class_counts"]["high_precision"], 1)
            self.assertEqual(
                summary["literature_evidence_precision_class_counts"]["low_precision_screening_only"],
                1,
            )
            self.assertEqual(summary["match_precision_class_counts"]["high_precision"], 1)
            self.assertEqual(summary["match_precision_gate_counts"]["strong_partial_allowed"], 1)
            self.assertEqual(summary["precision_review_match_rows"], 0)
            self.assertEqual(summary["strict_precursor_match_rows"], 1)
            self.assertEqual(summary["floor_rescue_review_rows"], 0)

    def test_cli_leading_three_writes_auditable_screening_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            evidence = root / "evidence.csv"
            out = root / "out"
            self.write_csv(
                features,
                [{
                    "feature_id": "F-leading",
                    "precursor_mz": "609.946",
                    "ion_mode": "NEG",
                    "top_ms2_fragments": "301.987;271.999;179.200",
                    "same_peak_status": "strict_ms1_ms2_same_peak_pass",
                    "assigned_conservative_name": "independent flavonoid family",
                }],
            )
            self.write_csv(
                evidence,
                [{
                    "source_id": "paper-row",
                    "source_doi": "10.1000/leading-three-cli",
                    "article_title": "Traceable coarse-screen paper",
                    "conservative_name": "Rutin",
                    "precursor_mz": "609.101",
                    "precursor_precision_class": "high_precision",
                    "ion_mode": "NEG",
                    "diagnostic_ms2": "301.123;271.111;151.200",
                }],
            )
            argv = [
                str(SCRIPT),
                "--features",
                str(features),
                "--literature-evidence",
                str(evidence),
                "--out-dir",
                str(out),
                "--ms1-match-mode",
                "leading_three",
                "--ms2-match-mode",
                "leading_three",
            ]
            with mock.patch.object(sys, "argv", argv):
                self.assertEqual(MODULE.main(), 0)
            with (out / "feature_literature_ms_matches.csv").open(
                newline="", encoding="utf-8-sig"
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["literature_match_status"], "custom_threshold_literature_screening_only")
            self.assertEqual(rows[0]["literature_ms1_match_mode"], "leading_three")
            self.assertEqual(rows[0]["literature_ms2_match_mode"], "leading_three")
            self.assertEqual(rows[0]["shared_fragment_count"], "2")
            summary = json.loads(
                (out / "feature_literature_ms_match_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["strong_matched_feature_count"], 0)
            self.assertEqual(summary["custom_threshold_screening_rows"], 1)
            self.assertTrue(summary["custom_threshold_screening_only"])


if __name__ == "__main__":
    unittest.main()


