from __future__ import annotations

import importlib.util
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "audit_literature_extraction_quality",
    SCRIPTS / "audit_literature_extraction_quality.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class LiteratureExtractionQualityTests(unittest.TestCase):
    def row(self) -> dict[str, str]:
        return {
            "source_id": "PMC_TEST_T1_2",
            "source_type": "open_full_text_table",
            "doi": "10.1000/test-ms",
            "source_doi": "10.1000/test-ms",
            "pmcid": "PMC_TEST",
            "fulltext_url": "https://example.invalid/fullTextXML",
            "xml_sha256": "a" * 64,
            "compound_name": "Caffeic acid a",
            "precursor_mz": "179.035000",
            "precursor_original_decimal_places": "3",
            "diagnostic_ms2": "135.044000;89.038000",
            "table_id": "T1",
            "table_row_index": "2",
            "formula_precursor_validation": "pass",
        }

    def test_automatic_gate_distinguishes_validity_from_source_replay(self) -> None:
        audited, failures = MODULE.automatic_row_audit(self.row())
        self.assertEqual(failures, [])
        self.assertEqual(audited["automatic_gate_status"], "pass")
        self.assertEqual(audited["source_replay_status"], "not_run")

    def test_automatic_gate_rejects_missing_lower_mass_product_ion(self) -> None:
        row = self.row()
        row["diagnostic_ms2"] = "190.000"
        audited, failures = MODULE.automatic_row_audit(row)
        self.assertEqual(audited["automatic_gate_status"], "fail")
        self.assertIn("missing_lower_mass_ms2_product_ion", failures)

    def test_source_replay_checks_cited_table_row(self) -> None:
        xml = (
            "<article><body><table-wrap id='T1'><table>"
            "<tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS</th></tr>"
            "<tr><td>Caffeic acid a</td><td>179.035</td><td>135.044; 89.038</td></tr>"
            "</table></table-wrap></body></article>"
        )
        root = ET.fromstring(xml)
        row = self.row()
        audited, _failures = MODULE.automatic_row_audit(row)
        MODULE.replay_row(
            row,
            audited,
            grids=MODULE.table_grids(root),
            current_xml_sha256="a" * 64,
            source_doi="10.1000/test-ms",
        )
        self.assertEqual(audited["source_four_field_match"], "true")
        self.assertEqual(audited["source_name_match"], "true")
        self.assertEqual(audited["source_precursor_match"], "true")
        self.assertEqual(audited["source_ms2_all_match"], "true")

    def test_gold_key_is_order_independent_for_fragments(self) -> None:
        left = self.row()
        right = self.row()
        right["diagnostic_ms2"] = "89.038;135.044"
        self.assertEqual(MODULE.exact_gold_key(left), MODULE.exact_gold_key(right))

    def test_name_normalization_does_not_strip_plain_chemical_names(self) -> None:
        self.assertEqual(MODULE.normalized_name("+/− Catechin"), "catechin")
        self.assertEqual(MODULE.normalized_name("* Ferulic acid"), "ferulicacid")
        self.assertEqual(MODULE.normalized_name("9. Ellagic Acid"), "ellagicacid")

    def test_source_mass_scan_keeps_close_theoretical_and_observed_values(self) -> None:
        values = MODULE.raw_numeric_values("341.1078 | 341.1088 | 179")
        self.assertEqual(values, [341.1078, 341.1088, 179.0])


if __name__ == "__main__":
    unittest.main()
