from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "benchmark_literature_ai_extraction",
    SCRIPTS / "benchmark_literature_ai_extraction.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BenchmarkLiteratureAiExtractionTests(unittest.TestCase):
    def row(self) -> dict[str, str]:
        return {
            "doi": "10.1000/test-ms",
            "pmcid": "PMC_TEST",
            "table_id": "T1",
            "table_row_index": "2",
            "compound_name": "Caffeic acid",
            "precursor_mz": "179.035000",
            "diagnostic_ms2": "135.044000;89.038000",
            "ion_mode": "NEG",
            "adduct": "[M-H]-",
            "formula": "C9H8O4",
        }

    def test_field_matching_accepts_numeric_formatting(self) -> None:
        expected = self.row()
        predicted = {
            "doi": "10.1000/test-ms",
            "compound_name": "Caffeic acid",
            "precursor_mz": "179.035",
            "diagnostic_ms2": "89.038;135.044",
            "ion_mode": "NEG",
            "adduct": "[M-H]-",
            "formula": "C 9 H 8 O 4",
        }
        matches = MODULE.field_matches(expected, predicted)
        self.assertTrue(all(matches.values()))

    def test_field_matching_normalizes_ion_and_adduct_notation(self) -> None:
        expected = self.row()
        predicted = {
            "doi": expected["doi"],
            "compound_name": expected["compound_name"],
            "precursor_mz": expected["precursor_mz"],
            "diagnostic_ms2": expected["diagnostic_ms2"],
            "ion_mode": "negative ion mode",
            "adduct": "[M − H] −",
            "formula": expected["formula"],
        }
        matches = MODULE.field_matches(expected, predicted)
        self.assertTrue(matches["ion_mode"])
        self.assertTrue(matches["adduct"])

    def test_field_matching_rejects_missing_core_fragment(self) -> None:
        expected = self.row()
        predicted = {
            "doi": expected["doi"],
            "compound_name": expected["compound_name"],
            "precursor_mz": expected["precursor_mz"],
            "diagnostic_ms2": "135.044",
            "ion_mode": "NEG",
            "adduct": expected["adduct"],
            "formula": expected["formula"],
        }
        matches = MODULE.field_matches(expected, predicted)
        self.assertFalse(matches["diagnostic_ms2"])

    def test_name_matching_ignores_molecular_weight_metadata(self) -> None:
        expected = self.row()
        expected["compound_name"] = "Apigenin (Mr 270.24)"
        predicted = {
            "doi": expected["doi"],
            "compound_name": "Apigenin",
            "precursor_mz": expected["precursor_mz"],
            "diagnostic_ms2": expected["diagnostic_ms2"],
            "ion_mode": expected["ion_mode"],
            "adduct": expected["adduct"],
            "formula": expected["formula"],
        }
        self.assertTrue(MODULE.field_matches(expected, predicted)["compound_name"])

    def test_table_snippet_contains_header_and_target_row(self) -> None:
        xml = (
            "<article><body><table-wrap id='T1'><caption>MS table</caption><table>"
            "<tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS</th></tr>"
            "<tr><td>Caffeic acid</td><td>179.035</td><td>135.044; 89.038</td></tr>"
            "</table></table-wrap></body></article>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "PMC_TEST.xml"
            path.write_text(xml, encoding="utf-8")
            snippet = MODULE.extract_table_snippet(path, self.row())
        self.assertIn("Precursor m/z", snippet)
        self.assertIn("Caffeic acid", snippet)
        self.assertIn("10.1000/test-ms", snippet)

    def test_source_canonical_expected_uses_measured_precursor_and_product_column(self) -> None:
        row = self.row()
        snippet = (
            '{"header_cells":["Measured m/z","Exact m/z","Product ions (m/z)","Collision Energy"],'
            '"target_cells":["181","181.1199","41.03, 43.05","76"]}'
        )
        expected = MODULE.source_canonical_expected(row, snippet)
        self.assertEqual(expected["precursor_mz"], "181.0")
        self.assertEqual(expected["diagnostic_ms2"], "41.030000;43.050000")

    def test_source_canonical_expected_removes_precursor_from_msms_cell(self) -> None:
        row = self.row()
        row["precursor_mz"] = "111.0082"
        snippet = (
            '{"header_cells":["Precursor Ion (m/z)","MS/MS (m/z)"],'
            '"target_cells":["111.0082","111,87"]}'
        )
        expected = MODULE.source_canonical_expected(row, snippet)
        self.assertEqual(expected["precursor_mz"], "111.0082")
        self.assertEqual(expected["diagnostic_ms2"], "87.000000")

    def test_source_canonical_expected_merges_continuation_fragments(self) -> None:
        row = self.row()
        row["precursor_mz"] = "137.1"
        snippet = (
            '{"header_cells":["Compound","Precursor Ion (m/z)","Product Ion (m/z)"],'
            '"target_cells":["Tyrosol","137.1","119.3"],'
            '"target_cell_rows":[["Tyrosol","137.1","119.3"],["Tyrosol","137.1","106.3"]]}'
        )
        expected = MODULE.source_canonical_expected(row, snippet)
        self.assertEqual(expected["diagnostic_ms2"], "119.300000;106.300000")

    def test_multi_polarity_table_is_not_scored_as_one_record(self) -> None:
        snippet = '{"header_cells":["Compound","[M + H]+","Fragment Ions","[M - H]-","Fragment Ions"]}'
        self.assertTrue(MODULE.multi_polarity_schema_block(snippet))
        single = '{"header_cells":["Compound","[M - H]-","MS/MS fragments"]}'
        self.assertFalse(MODULE.multi_polarity_schema_block(single))


if __name__ == "__main__":
    unittest.main()
