from __future__ import annotations

import unittest

from plantms_agent.result_workbench_widgets import (
    literature_precursor_difference,
    neutral_monoisotopic_mass,
    theoretical_precursor_evidence,
)


class ResultWorkbenchMassAccuracyTests(unittest.TestCase):
    def test_neutral_monoisotopic_mass_uses_elemental_formula(self) -> None:
        mass = neutral_monoisotopic_mass("C20H20O7")
        self.assertIsNotNone(mass)
        self.assertAlmostEqual(float(mass), 372.12090298159, places=9)

    def test_theoretical_error_uses_formula_and_adduct(self) -> None:
        result = theoretical_precursor_evidence(
            {
                "precursor_mz": "371.113627",
                "substance_literature_formula": "C20H20O7",
                "substance_literature_adduct": "[M-H]-",
            }
        )
        self.assertEqual(result["status"], "calculated")
        self.assertAlmostEqual(float(result["theoretical_mz"]), 371.113626514969, places=9)
        self.assertAlmostEqual(float(result["ppm_error"]), 0.001307, places=5)

    def test_literature_difference_is_not_theoretical_error(self) -> None:
        row = {
            "precursor_mz": "371.19641",
            "substance_literature_reference_precursor_mz": "371.00000",
        }
        literature = literature_precursor_difference(row)
        theoretical = theoretical_precursor_evidence(row)
        self.assertIsNotNone(literature)
        self.assertAlmostEqual(float(literature["ppm_difference"]), 529.4070, places=3)
        self.assertEqual(theoretical["status"], "missing_or_unparseable_formula")

    def test_theoretical_error_refuses_unsupported_adduct(self) -> None:
        result = theoretical_precursor_evidence(
            {"precursor_mz": "371.1", "formula": "C20H20O7", "adduct": "unknown"}
        )
        self.assertEqual(result["status"], "missing_or_unsupported_adduct")


if __name__ == "__main__":
    unittest.main()
