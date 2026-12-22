from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "devtools" / "benchmark_public_spectral_library.py"


def load_module():
    spec = importlib.util.spec_from_file_location("plantms_public_spectral_benchmark", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PublicSpectralBenchmarkTests(unittest.TestCase):
    def test_compound_mode_adduct_groups_are_split_without_query_leakage(self) -> None:
        module = load_module()
        spectra = []
        for compound_index, name in enumerate(("A", "B", "C")):
            for spectrum_index in range(2):
                spectra.append({
                    "name": name,
                    "precursor_mz": 100.0 + compound_index,
                    "polarity": "POS",
                    "adduct": "[M+H]+",
                    "instrument_type": f"I{spectrum_index}",
                    "spectrum_id": f"{name}{spectrum_index}",
                    "peaks": [(50.0, 100.0), (60.0, 80.0), (70.0, 60.0)],
                })
        reference, queries, truth = module.split_records(spectra)
        self.assertEqual(len(reference), 3)
        self.assertEqual(sum(len(queries[split]) for split in module.SPLITS), 3)
        for row in truth:
            self.assertNotEqual(row["query_accession"], row["reference_accession"])

        _reference2, _queries2, truth2 = module.split_records(list(reversed(spectra)))
        self.assertEqual(
            {row["true_name"]: row["split"] for row in truth},
            {row["true_name"]: row["split"] for row in truth2},
        )

    def test_evaluation_counts_wrong_known_name_and_unknown_false_positive(self) -> None:
        module = load_module()
        truth = [
            {"feature_id": "K", "expected_known": "yes", "true_name_normalized": "quercetin"},
            {"feature_id": "U", "expected_known": "no", "true_name_normalized": "unknown"},
        ]
        matches = {
            "K": {"library_compound": "Wrong", "cosine": "0.95", "shared_bins": "6", "target_decoy_margin": "0.3"},
            "U": {"library_compound": "Wrong", "cosine": "0.95", "shared_bins": "6", "target_decoy_margin": "0.3"},
        }
        result = module.evaluate(truth, matches, 0.90, 5, 0.05)
        self.assertEqual(result["counts"]["known_wrong_name"], 1)
        self.assertEqual(result["counts"]["unknown_false_positive"], 1)
        self.assertEqual(result["precision"], 0.0)

    def test_only_declared_synonyms_with_the_same_structure_are_exact(self) -> None:
        module = load_module()
        truth = [{
            "feature_id": "K",
            "expected_known": "yes",
            "exact_evaluable": "yes",
            "true_name_normalized": "rutin",
            "true_structure_key": "inchikey:ABCDEFGHIJKLMN-ABCDEFGHIJ-A",
        }]
        matches = {"K": {
            "library_compound": "Quercetin 3-O-rutinoside",
            "library_inchikey": "ABCDEFGHIJKLMN-ABCDEFGHIJ-A",
            "cosine": "0.95",
            "shared_bins": "6",
            "target_decoy_margin": "0.3",
        }}
        result = module.evaluate(truth, matches, 0.90, 5, 0.05)
        self.assertEqual(result["counts"]["known_exact_correct"], 1)
        self.assertEqual(result["precision"], 1.0)

    def test_declared_isomer_family_is_not_exact_evaluable(self) -> None:
        module = load_module()
        spectra = []
        for name in ("Gallocatechin", "Epigallocatechin"):
            for index in range(2):
                spectra.append({
                    "name": name,
                    "inchikey": "XMOCLSLCDHWDHP-UHFFFAOYSA-N",
                    "precursor_mz": 305.066,
                    "polarity": "NEG",
                    "adduct": "[M-H]-",
                    "instrument_type": "QTOF",
                    "spectrum_id": f"{name}-{index}",
                    "peaks": [(100.0, 100.0), (150.0, 80.0), (200.0, 60.0)],
                })
        _reference, _queries, truth = module.split_records(spectra)
        self.assertTrue(truth)
        self.assertTrue(all(row["exact_evaluable"] == "no" for row in truth))
        self.assertTrue(all(row["structure_name_ambiguity"] == "no" for row in truth))

    def test_same_structure_with_unmapped_distinct_names_is_protected(self) -> None:
        module = load_module()
        spectra = []
        for name in ("Compound alpha", "Compound beta"):
            for index in range(2):
                spectra.append({
                    "name": name,
                    "inchikey": "ABCDEFGHIJKLMN-ABCDEFGHIJ-A",
                    "precursor_mz": 300.1,
                    "polarity": "POS",
                    "adduct": "[M+H]+",
                    "instrument_type": "QTOF",
                    "spectrum_id": f"{name}-{index}",
                    "peaks": [(100.0, 100.0), (150.0, 80.0), (200.0, 60.0)],
                })
        _reference, _queries, truth = module.split_records(spectra)
        self.assertTrue(truth)
        self.assertTrue(all(row["exact_evaluable"] == "no" for row in truth))
        self.assertTrue(all(row["structure_name_ambiguity"] == "yes" for row in truth))


if __name__ == "__main__":
    unittest.main()
