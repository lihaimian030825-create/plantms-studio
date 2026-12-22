from __future__ import annotations

import csv
import importlib.util
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "harvest_open_literature_ms_evidence.py"
SPEC = importlib.util.spec_from_file_location("harvest_open_literature_ms_evidence", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class OpenLiteratureMsHarvestTests(unittest.TestCase):
    def test_extracts_only_rows_with_precursor_and_ms2(self) -> None:
        root = ET.fromstring(
            """
            <article><body><table-wrap id="T1"><label>Table 1</label><caption><p>Negative ESI</p></caption>
            <table><tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS fragments</th><th>RT</th></tr>
            <tr><td>Quercetin hexoside</td><td>[M-H]- 463.088</td><td>301.035, 300.027, 271.024</td><td>5.2</td></tr>
            <tr><td>Method only row</td><td>500.000</td><td>-</td><td>6.0</td></tr>
            </table></table-wrap></body></article>
            """
        )
        article = {
            "doi": "10.1000/example",
            "pmcid": "PMC1",
            "title": "Example",
            "journal": "Test",
            "year": "2025",
            "license": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "fulltext_url": "https://example/fulltext",
        }
        rows, _ = MODULE.extract_table_rows(root, article, "hash")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["precursor_mz"], "463.088000")
        self.assertEqual(rows[0]["diagnostic_ms2"], "301.035000;300.027000;271.024000")
        self.assertEqual(rows[0]["ion_mode"], "NEG")
        self.assertEqual(rows[0]["source_location"], "T1:row_2")

    def test_rejects_table_without_ms2_header(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='T2'><table><tr><th>Compound</th><th>m/z</th></tr>"
            "<tr><td>Rutin</td><td>609.146</td></tr></table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(root, {"doi": "10.1000/x", "pmcid": "PMC2"}, "hash")
        self.assertEqual(rows, [])
        self.assertEqual(rejected[0]["reason"], "table_missing_name_precursor_or_ms2_header")

    def test_noncommercial_license_is_not_commercial_compatible(self) -> None:
        self.assertFalse(MODULE.commercial_license("CC BY-NC 4.0"))
        self.assertFalse(MODULE.commercial_license("Creative Commons Non Commercial 4.0"))
        self.assertTrue(MODULE.commercial_license("Creative Commons Attribution 4.0"))

    def test_mrm_voltage_column_is_not_used_as_product_ion(self) -> None:
        root = ET.fromstring(
            """
            <article><body><table-wrap id="T3"><caption><p>Negative ion mode</p></caption><table>
            <tr><th>Analyte Compounds</th><th>Precursor Ion (m/z)</th><th>Fragment/V</th>
            <th>Production (m/z) Quantitative/Qualitative</th><th>Collision Energy/V</th></tr>
            <tr><td>Punicalagin</td><td>541</td><td>80</td><td>301/275</td><td>76</td></tr>
            </table></table-wrap></body></article>
            """
        )
        rows, _ = MODULE.extract_table_rows(
            root,
            {"doi": "10.1000/mrm", "pmcid": "PMC3", "license": "CC BY 4.0"},
            "hash",
        )
        self.assertEqual(rows[0]["diagnostic_ms2"], "301.000000;275.000000")

    def test_q1_q3_mrm_transitions_are_merged_without_voltage_leakage(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TQ'><caption><p>MRM transitions</p></caption><table>"
            "<tr><th>Class</th><th>Q1</th><th>Q3</th><th>RT(min)</th><th>Analyte</th>"
            "<th>DP(V)</th><th>EP(V)</th><th>CE(V)</th><th>CXP(V)</th></tr>"
            "<tr><td rowspan='2'>Flavonoids</td><td>609</td><td>300</td><td>14.75</td><td>Rutin 1</td>"
            "<td>-100</td><td>-10</td><td>-50</td><td>-10</td></tr>"
            "<tr><td>609</td><td>270.8</td><td>14.75</td><td>Rutin 2</td>"
            "<td>-100</td><td>-10</td><td>-50</td><td>-10</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/q1-q3", "pmcid": "PMCQ1Q3"}, "hash"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["compound_name"], "Rutin")
        self.assertEqual(rows[0]["precursor_mz"], "609.000000")
        self.assertEqual(rows[0]["diagnostic_ms2"], "300.000000;270.800000")
        self.assertEqual(rows[0]["precursor_column_header"], "Q1")
        self.assertEqual(rows[0]["fragment_column_header"], "Q3")

    def test_formula_precursor_conflict_is_rejected(self) -> None:
        root = ET.fromstring(
            """
            <article><body><table-wrap id="T4"><caption><p>Negative ion mode</p></caption><table>
            <tr><th>Compound</th><th>Deprotonated molecule [M-H]- (m/z)</th>
            <th>MS/MS fragments</th><th>Formula</th></tr>
            <tr><td>Caffeic acid</td><td>179.2911</td><td>135.044</td><td>C9H8O4</td></tr>
            <tr><td>Quercetin hexoside</td><td>463.0882</td><td>301.035</td><td>C21H20O12</td></tr>
            </table></table-wrap></body></article>
            """
        )
        rows, rejected = MODULE.extract_table_rows(
            root,
            {"doi": "10.1000/formula", "pmcid": "PMC4", "license": "CC BY 4.0"},
            "hash",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["compound_name"], "Quercetin hexoside")
        self.assertEqual(rows[0]["formula_precursor_validation"], "pass")
        self.assertEqual(rejected[0]["reason"], "row_formula_precursor_conflict")
        self.assertEqual(rejected[0]["compound_name"], "Caffeic acid")

    def test_unbracketed_adduct_is_normalized(self) -> None:
        self.assertEqual(MODULE.infer_adduct("301.2 M-H"), "[M-H]-")
        self.assertEqual(MODULE.infer_adduct("303.1 M + H"), "[M+H]+")

    def test_formate_and_doubly_deprotonated_adducts_are_validated(self) -> None:
        self.assertEqual(MODULE.infer_adduct("[M+HCOO]-"), "[M+HCOO]-")
        self.assertEqual(MODULE.infer_adduct("[M+FA-H]-"), "[M+HCOO]-")
        self.assertEqual(MODULE.infer_adduct("[M-2H]2-"), "[M-2H]2-")
        formate = MODULE.validate_formula_precursor(
            "C45H76O24", "[M+HCOO]-", 1045.4705, "1045.4705"
        )
        doubly_charged = MODULE.validate_formula_precursor(
            "C75H62O30", "[M-2H]2-", 720.1604, "720.1604"
        )
        self.assertEqual(formate["status"], "pass")
        self.assertEqual(doubly_charged["status"], "pass")

    def test_precursor_header_priority_excludes_calculated_and_error_columns(self) -> None:
        headers = [
            "Compound", "Theoretical m/z", "m/z", "Observed m/z", "M-H", "M+H",
            "Mass error (ppm)", "Product ions (m/z)",
        ]
        indexes = MODULE.header_indexes(headers)
        self.assertEqual(indexes["precursor"], 5)
        self.assertEqual(headers[indexes["precursor"]], "M+H")
        calculated = MODULE.header_indexes(
            ["Compound", "Calculated [M+H]+", "m/z", "Observed m/z", "Product ions (m/z)"]
        )
        self.assertEqual(calculated["precursor"], 3)
        ambiguous = MODULE.header_indexes(["Compound", "m/z", "m/z", "Product ions (m/z)"])
        self.assertNotIn("precursor", ambiguous)

    def test_name_column_priority_rejects_class_and_selects_compound_name(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TName'><table>"
            "<tr><th>Compound Class</th><th>Compound Name</th><th>Precursor [M-H]- m/z</th>"
            "<th>Product ions (m/z)</th></tr>"
            "<tr><td>Flavonoid</td><td>Catechin</td><td>289.071</td><td>151;123</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/name-priority", "pmcid": "PMCNAME"}, "hash"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(rows[0]["compound_name"], "Catechin")

    def test_duplicate_generic_compound_columns_select_chemical_name_column(self) -> None:
        data_rows = []
        for index, chemical_name in enumerate(("Apigenin glucoside", "Quercetin", "Kaempferol"), start=1):
            data_rows.append(
                f"<tr><td>Origanum vulgare</td><td>{chemical_name}</td><td>{400 + index}.000</td>"
                f"<td>{200 + index}.000</td></tr>"
            )
        root = ET.fromstring(
            "<article><table-wrap id='TGeneric'><table>"
            "<tr><th>Compound</th><th>Compound</th><th>[M-H]-</th><th>MS/MS</th></tr>"
            + "".join(data_rows)
            + "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/generic-compound", "pmcid": "PMCGENERIC"}, "hash"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(
            [row["compound_name"] for row in rows],
            ["Apigenin glucoside", "Quercetin", "Kaempferol"],
        )

    def test_ion_dot_mode_and_exact_ion_headers_are_recognized(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TIon'><table>"
            "<tr><th>Compound</th><th>Parent ion (m/z)</th><th>Daughter ions</th><th>Ion. Mode</th></tr>"
            "<tr><td>Coumarin</td><td>147.05</td><td>103.2;91.0</td><td>Pos</td></tr>"
            "<tr><td>Gallic acid</td><td>168.85</td><td>125.2;79.2</td><td>Neg</td></tr>"
            "</table></table-wrap>"
            "<table-wrap id='TExactIon'><table>"
            "<tr><th>Compound</th><th>Ion</th><th>Precursor m/z</th><th>Product ions (m/z)</th></tr>"
            "<tr><td>Rutin</td><td>[M-H]-</td><td>609.146</td><td>301.035</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/ion-dot-mode", "pmcid": "PMCION"}, "hash"
        )
        self.assertEqual(rejected, [])
        by_name = {row["compound_name"]: row for row in rows}
        self.assertEqual(by_name["Coumarin"]["polarity"], "POS")
        self.assertEqual(by_name["Gallic acid"]["polarity"], "NEG")
        self.assertEqual(by_name["Rutin"]["adduct"], "[M-H]-")

    def test_precursor_precision_controls_formula_validation_language(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TPrecision'><table>"
            "<tr><th>Compound</th><th>Formula</th><th>Precursor [M-H]- m/z</th>"
            "<th>Product ions (m/z)</th></tr>"
            "<tr><td>High precision</td><td>C21H20O12</td><td>463.088</td><td>301.035</td></tr>"
            "<tr><td>Medium precision</td><td>C21H20O12</td><td>463.09</td><td>301.04</td></tr>"
            "<tr><td>Low precision</td><td>C21H20O12</td><td>463</td><td>301</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/precision", "pmcid": "PMCPREC"}, "hash"
        )
        self.assertEqual(rejected, [])
        by_name = {row["compound_name"]: row for row in rows}
        self.assertEqual(by_name["High precision"]["precursor_precision_status"], "high_precision")
        self.assertEqual(by_name["High precision"]["formula_precursor_validation"], "pass")
        self.assertEqual(
            by_name["Medium precision"]["formula_precursor_validation"],
            "review_formula_precursor_consistent_medium_precision",
        )
        self.assertEqual(by_name["Low precision"]["precursor_precision_status"], "low_precision_screening_only")
        self.assertEqual(
            by_name["Low precision"]["formula_precursor_validation"],
            "screening_only_formula_precursor_consistent_low_precision",
        )
        resumed, resume_rejected = MODULE.normalize_existing_rows_with_rejections([{
            "compound_name": "Resumed low precision",
            "formula": "C21H20O12",
            "adduct": "[M-H]-",
            "precursor_mz": "463.000000",
            "precursor_cell_raw": "463",
            "diagnostic_ms2": "301.000000",
            "doi": "10.1000/resume-precision",
        }])
        self.assertEqual(resume_rejected, [])
        self.assertEqual(resumed[0]["precursor_original_decimal_places"], "0")
        self.assertEqual(resumed[0]["precursor_precision_status"], "low_precision_screening_only")
        self.assertNotEqual(resumed[0]["formula_precursor_validation"], "pass")

    def test_quarantined_doi_rejects_every_data_row(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TQuarantine'><table>"
            "<tr><th>Compound Identity</th><th>Precursor m/z</th><th>MS2 (m/z)</th></tr>"
            "<tr><td>Gallic acid</td><td>169</td><td>125</td></tr>"
            "<tr><td>Neochlorogenic acid</td><td>153</td><td>108</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root,
            {"doi": "10.3390/molecules30040970", "pmcid": "PMCQUARANTINE"},
            "hash",
        )
        self.assertEqual(rows, [])
        self.assertEqual(len(rejected), 2)
        self.assertTrue(all(
            row["reason"] == "article_quarantined_confirmed_source_table_misalignment" for row in rejected
        ))
        existing, existing_rejected = MODULE.normalize_existing_rows_with_rejections([{
            "compound_name": "Gallic acid",
            "precursor_mz": "169",
            "diagnostic_ms2": "125",
            "doi": "10.3390/molecules30040970",
        }])
        self.assertEqual(existing, [])
        self.assertEqual(
            existing_rejected[0]["reason"],
            "existing_row_quarantined_confirmed_source_table_misalignment",
        )

    def test_slash_mixed_header_uses_row_position_for_adduct(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TSlash'><table>"
            "<tr><th>Compound</th><th>[M-H]-/[M+H]+ (m/z)</th><th>MS2 (m/z)</th></tr>"
            "<tr><td>Negative compound</td><td>463/-</td><td>301</td></tr>"
            "<tr><td>Positive compound</td><td>-/303</td><td>153</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/slash-position", "pmcid": "PMCSLASH"}, "hash"
        )
        self.assertEqual(rejected, [])
        by_name = {row["compound_name"]: row for row in rows}
        self.assertEqual(by_name["Negative compound"]["adduct"], "[M-H]-")
        self.assertEqual(by_name["Negative compound"]["polarity"], "NEG")
        self.assertEqual(by_name["Positive compound"]["adduct"], "[M+H]+")
        self.assertEqual(by_name["Positive compound"]["polarity"], "POS")
        self.assertTrue(all(
            row["adduct_parse_status"] == "valid_row_position_mixed_header_adduct" for row in rows
        ))

    def test_formula_precursor_infers_only_a_unique_adduct(self) -> None:
        unique = MODULE.infer_unique_formula_precursor_adduct("C21H20O12", "", 463.0882, "463.0882")
        ambiguous = MODULE.infer_unique_formula_precursor_adduct("C10H10O2", "POS", 162.5, "162.5")
        self.assertEqual(unique, "[M-H]-")
        self.assertEqual(ambiguous, "")

    def test_rowspan_continuation_rows_merge_ms2_and_manifest_counts(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TRowspan'><table>"
            "<tr><th>Compound</th><th>RT</th><th>Precursor [M-H]- m/z</th><th>MS/MS fragments</th></tr>"
            "<tr><td rowspan='2'>Rutin</td><td rowspan='2'>5.2</td><td rowspan='2'>609.146</td><td>301.035</td></tr>"
            "<tr><td>271.024</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/rowspan", "pmcid": "PMCROWSPAN"}, "hash"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["diagnostic_ms2"], "301.035000;271.024000")
        self.assertEqual(rows[0]["table_row_index"], "2;3")
        self.assertEqual(rows[0]["source_location"], "TRowspan:rows_2;3")
        self.assertEqual(rows[0]["continuation_row_count"], "2")
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            MODULE.write_checkpoint_manifest(
                out_dir,
                1,
                [{"pmcid": "PMCROWSPAN", "doi": "10.1000/rowspan"}],
                [],
                rows,
                [],
                False,
            )
            manifest = json.loads((out_dir / "literature_ms_harvest_manifest.json").read_text())
            self.assertEqual(manifest["rowspan_continuation_groups_merged"], 1)
            self.assertEqual(manifest["rowspan_continuation_rows_collapsed"], 1)

    def test_illegal_and_mixed_adducts_are_not_emitted(self) -> None:
        self.assertEqual(
            MODULE.infer_adduct_with_status("[M-H]+"),
            ("", "invalid_chemical_adduct"),
        )
        self.assertEqual(
            MODULE.infer_adduct_with_status("[M+H]-"),
            ("", "invalid_chemical_adduct"),
        )
        self.assertEqual(MODULE.infer_adduct_with_status("M-H+"), ("", "invalid_chemical_adduct"))
        self.assertEqual(MODULE.infer_polarity("", "M-H+"), "")
        self.assertEqual(
            MODULE.infer_adduct_with_status("[M-H]- / [M+H]+"),
            ("", "ambiguous_mixed_adducts"),
        )
        self.assertEqual(MODULE.infer_polarity("", "ESI (+/-)"), "")

    def test_mixed_mode_185_row_table_uses_row_ionic_formula(self) -> None:
        data_rows = []
        for index in range(92):
            data_rows.append(
                f"<tr><td>Negative compound {index}</td><td>C21H9O9&#8722;</td>"
                f"<td>{300 + index}.100</td><td>{100 + index}.050</td></tr>"
            )
            data_rows.append(
                f"<tr><td>Positive compound {index}</td><td>C20H21O4+</td>"
                f"<td>{500 + index}.100</td><td>{150 + index}.050</td></tr>"
            )
        data_rows.append(
            "<tr><td>Ambiguous compound</td><td></td><td>700.100</td><td>300.050</td></tr>"
        )
        root = ET.fromstring(
            "<article><table-wrap id='T185'><caption><p>Positive and negative ion mode</p></caption><table>"
            "<tr><th>Compound</th><th>Ionic Formula</th>"
            "<th>Molecular ion (m/z) (M + H) &#8722; /(M + H) +</th><th>MS/MS (m/z)</th></tr>"
            + "".join(data_rows)
            + "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/mixed-185", "pmcid": "PMC185", "license": "CC BY 4.0"}, "hash"
        )
        self.assertEqual(len(rows), 185)
        self.assertEqual(rejected, [])
        self.assertEqual(sum(row["polarity"] == "NEG" for row in rows), 92)
        self.assertEqual(sum(row["polarity"] == "POS" for row in rows), 92)
        ambiguous = next(row for row in rows if row["compound_name"] == "Ambiguous compound")
        self.assertEqual(ambiguous["polarity"], "")
        self.assertEqual(ambiguous["adduct"], "")
        self.assertEqual(ambiguous["polarity_inference_source"], "ambiguous_precursor_column_header")
        negative = next(row for row in rows if row["compound_name"] == "Negative compound 0")
        positive = next(row for row in rows if row["compound_name"] == "Positive compound 0")
        for field in (
            "precursor_column_header", "fragment_column_header", "polarity_inference_source", "adduct_parse_status"
        ):
            self.assertIn(field, negative)
        self.assertEqual(negative["polarity_inference_source"], "row_ionic_formula_or_polarity")
        self.assertEqual(positive["polarity_inference_source"], "row_ionic_formula_or_polarity")
        self.assertEqual(negative["adduct_parse_status"], "invalid_chemical_adduct")
        self.assertEqual(negative["adduct"], "")
        self.assertEqual(positive["adduct"], "")
        self.assertEqual(
            negative["precursor_column_header"], "Molecular ion (m/z) (M + H) − /(M + H) +"
        )
        self.assertEqual(negative["fragment_column_header"], "MS/MS (m/z)")

    def test_dual_precursor_58_row_table_selects_m_plus_h_without_fallback(self) -> None:
        formula = "C10H10O2"
        expected = MODULE.formula_mass(formula) + MODULE.ADDUCT_MASS_SHIFT["[M+H]+"]
        data_rows = []
        for index in range(58):
            selected = 200.0 if index == 57 else expected
            data_rows.append(
                f"<tr><td>Candidate {index}</td><td>{formula}</td><td>{expected:.6f}</td>"
                f"<td>{expected:.6f}</td><td>{selected:.6f}</td><td>100.000</td></tr>"
            )
        root = ET.fromstring(
            "<article><table-wrap id='T58'><table>"
            "<tr><th>Compound</th><th>Formula</th><th>Calculated m/z</th><th>m/z</th>"
            "<th>[M+H]+</th><th>Product ions (m/z)</th></tr>"
            + "".join(data_rows)
            + "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/dual-58", "pmcid": "PMC58", "license": "CC BY 4.0"}, "hash"
        )
        self.assertEqual(len(rows), 57)
        self.assertEqual({row["precursor_column_header"] for row in rows}, {"[M+H]+"})
        self.assertTrue(all(row["adduct"] == "[M+H]+" for row in rows))
        conflict = [row for row in rejected if row.get("reason") == "row_formula_precursor_conflict"]
        self.assertEqual(len(conflict), 1)
        self.assertEqual(conflict[0]["compound_name"], "Candidate 57")
        self.assertEqual(conflict[0]["precursor_mz"], "200.000000")
        self.assertEqual(conflict[0]["precursor_column_header"], "[M+H]+")

    def test_invalid_adduct_rows_keep_empty_adduct_with_explicit_audit(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='TBad'><caption><p>Positive and negative mode</p></caption><table>"
            "<tr><th>Compound</th><th>Ionic formula</th><th>Precursor m/z</th>"
            "<th>Product ions (m/z)</th></tr>"
            "<tr><td>Illegal ion</td><td>[M-H]+</td><td>301.0</td><td>151.0</td></tr>"
            "<tr><td>Mixed ion</td><td>[M-H]- / [M+H]+</td><td>401.0</td><td>201.0</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/bad-adduct", "pmcid": "PMCBAD", "license": "CC BY 4.0"}, "hash"
        )
        self.assertEqual(rejected, [])
        self.assertEqual(len(rows), 2)
        by_name = {row["compound_name"]: row for row in rows}
        self.assertEqual(by_name["Illegal ion"]["adduct"], "")
        self.assertEqual(by_name["Illegal ion"]["adduct_parse_status"], "invalid_chemical_adduct")
        self.assertEqual(by_name["Mixed ion"]["adduct"], "")
        self.assertEqual(by_name["Mixed ion"]["adduct_parse_status"], "ambiguous_mixed_adducts")
        self.assertTrue(all(row["polarity"] == "" for row in rows))

    def test_energy_voltage_and_score_columns_are_not_ms2(self) -> None:
        for header in ("MS/MS (CE, eV)", "Fragmentation voltage", "Fragmentation Score"):
            with self.subTest(header=header):
                root = ET.fromstring(
                    "<article><table-wrap id='T'><table>"
                    f"<tr><th>Compound</th><th>Precursor [M-H]- m/z</th><th>{header}</th></tr>"
                    "<tr><td>Quercetin</td><td>301.035</td><td>25;35</td></tr>"
                    "</table></table-wrap></article>"
                )
                rows, rejected = MODULE.extract_table_rows(
                    root, {"doi": "10.1000/energy", "pmcid": "PMC5"}, "hash"
                )
                self.assertEqual(rows, [])
                self.assertEqual(rejected[0]["reason"], "table_missing_name_precursor_or_ms2_header")

    def test_relative_abundance_and_neutral_loss_numbers_are_not_ms2(self) -> None:
        ions = MODULE.parse_product_ions(
            "179.000 (100%), 151.000 (50%), neutral loss 162, 121.000 [M-H-180]"
        )
        self.assertEqual(ions, [179.0, 151.0, 121.0])

    def test_formula_conflict_uses_polarity_default_adduct_for_audit(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='T5'><caption><p>Negative ion mode</p></caption><table>"
            "<tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS fragments</th><th>Formula</th></tr>"
            "<tr><td>Caffeic acid</td><td>179.2911</td><td>135.044</td><td>C9H8O4</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/polarity", "pmcid": "PMC6"}, "hash"
        )
        self.assertEqual(rows, [])
        self.assertEqual(rejected[0]["reason"], "row_formula_precursor_conflict")
        self.assertEqual(rejected[0]["formula_validation_adduct"], "[M-H]-")
        self.assertEqual(rejected[0]["adduct"], "")

    def test_ionization_mode_header_supplies_polarity(self) -> None:
        root = ET.fromstring(
            """
            <article><body><table-wrap id="T5B"><table>
            <tr><th>Compound</th><th>Precursor ion (m/z)</th><th>Product ion (m/z)</th><th>Ionization Mode</th></tr>
            <tr><td>Quercetin</td><td>301.035</td><td>179.000;151.000</td><td>ESI(&#8722;)</td></tr>
            <tr><td>Cyanidin</td><td>287.055</td><td>241.000;213.000</td><td>ESI(&#65291;)</td></tr>
            </table></table-wrap></body></article>
            """
        )
        rows, _ = MODULE.extract_table_rows(
            root,
            {"doi": "10.1000/ionization", "pmcid": "PMC5B", "license": "CC BY 4.0"},
            "hash",
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ion_mode"], "NEG")
        self.assertEqual(rows[0]["polarity"], "NEG")
        self.assertEqual(rows[1]["ion_mode"], "POS")
        self.assertEqual(rows[1]["polarity"], "POS")

    def test_missing_doi_is_a_hard_gate(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='T6'><table>"
            "<tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS fragments</th></tr>"
            "<tr><td>Rutin</td><td>609.146</td><td>301.035</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(root, {"doi": "", "pmcid": "PMC7"}, "hash")
        self.assertEqual(rows, [])
        self.assertEqual(rejected[0]["reason"], "article_missing_or_invalid_doi")

    def test_invalid_new_rows_have_specific_rejection_reasons(self) -> None:
        root = ET.fromstring(
            "<article><table-wrap id='T6b'><table>"
            "<tr><th>Compound</th><th>Precursor m/z</th><th>MS/MS fragments</th></tr>"
            "<tr><td>Unknown</td><td>609.146</td><td>301.035</td></tr>"
            "<tr><td>Rutin</td><td>n/a</td><td>301.035</td></tr>"
            "<tr><td>Rutin</td><td>609.146</td><td>n/a</td></tr>"
            "<tr><td>Rutin</td><td>609.146</td><td>700.0</td></tr>"
            "</table></table-wrap></article>"
        )
        rows, rejected = MODULE.extract_table_rows(
            root, {"doi": "10.1000/invalid-rows", "pmcid": "PMC7B"}, "hash"
        )
        self.assertEqual(rows, [])
        self.assertEqual(
            {row["reason"] for row in rejected},
            {
                "row_missing_or_invalid_name",
                "row_missing_numeric_precursor",
                "row_missing_numeric_ms2",
                "row_missing_lower_mass_ms2_product_ion",
            },
        )

    def test_existing_rows_use_the_same_numeric_hard_gate(self) -> None:
        valid = {
            "compound_name": "Rutin",
            "precursor_mz": "609.146",
            "diagnostic_ms2": "301.035;271.024",
            "doi": "10.1000/valid",
        }
        rows = [
            valid,
            {**valid, "doi": "not-a-doi"},
            {**valid, "precursor_mz": "not-a-number"},
            {**valid, "diagnostic_ms2": "n/a"},
            {**valid, "diagnostic_ms2": "700.0"},
            {**valid, "compound_name": "Unknown"},
        ]
        accepted, rejected = MODULE.normalize_existing_rows_with_rejections(rows)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["precursor_mz"], "609.146000")
        self.assertEqual(len(rejected), 5)
        self.assertEqual(
            {row["reason"] for row in rejected},
            {
                "existing_row_missing_or_invalid_doi",
                "existing_row_missing_numeric_precursor",
                "existing_row_missing_numeric_ms2",
                "existing_row_missing_lower_mass_ms2_product_ion",
                "existing_row_missing_or_invalid_name",
            },
        )

    def test_commercial_only_requires_explicit_true_for_every_source(self) -> None:
        base = {
            "compound_name": "Rutin",
            "precursor_mz": "609.146000",
            "diagnostic_ms2": "301.035000",
            "doi": "10.1000/commercial",
        }
        existing = [{**base, "source_type": "existing_curated_literature_target"}]
        open_rows = [
            {
                **base,
                "doi": "10.1000/open",
                "source_type": "open_full_text_table",
                "commercial_use_allowed": "true",
            }
        ]
        combined, counts = MODULE.combine_evidence_rows(existing, open_rows, commercial_only=True)
        self.assertEqual(len(combined), 1)
        self.assertEqual(combined[0]["doi"], "10.1000/open")
        self.assertEqual(counts["commercial_existing_rows_excluded"], 1)
        self.assertEqual(counts["commercial_rows_excluded_total"], 1)

    def test_checkpoint_is_resumable_and_schema_guarded(self) -> None:
        article = {
            "pmcid": "PMC8",
            "doi": "10.1000/checkpoint",
            "title": "Checkpoint",
            "article_status": "usable_ms_evidence_found",
        }
        evidence = {
            "source_type": "open_full_text_table",
            "pmcid": "PMC8",
            "doi": "10.1000/checkpoint",
            "source_doi": "10.1000/checkpoint",
            "compound_name": "Rutin",
            "conservative_name": "Rutin",
            "precursor_mz": "609.146",
            "diagnostic_ms2": "301.035;271.024",
            "commercial_use_allowed": "true",
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            polluted = {**evidence, "precursor_mz": "not-a-number"}
            MODULE.write_checkpoint_manifest(out_dir, 10, [article], [], [evidence, polluted], [], True)
            manifest = json.loads((out_dir / "literature_ms_harvest_manifest.json").read_text())
            self.assertEqual(manifest["schema_version"], MODULE.HARVEST_SCHEMA_VERSION)
            self.assertEqual(manifest["status"], "checkpoint_open_literature_ms_harvest")
            articles, evidence_rows, rejected, _ = MODULE.load_prior_harvest(out_dir, commercial_only=True)
            self.assertEqual(len(articles), 1)
            self.assertEqual(len(evidence_rows), 1)
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0]["reason"], "resume_prior_existing_row_missing_numeric_precursor")
            with self.assertRaisesRegex(ValueError, "commercial_only mode does not match"):
                MODULE.load_prior_harvest(out_dir, commercial_only=False)
            manifest["schema_version"] = 1
            (out_dir / "literature_ms_harvest_manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "not safe to resume"):
                MODULE.load_prior_harvest(out_dir, commercial_only=True)

    def test_search_resume_deduplicates_by_doi_as_well_as_pmcid(self) -> None:
        payload = {
            "resultList": {
                "result": [{"pmcid": "PMC_NEW", "doi": "10.1000/same", "title": "Duplicate"}]
            },
            "nextCursorMark": "",
        }
        with mock.patch.object(MODULE, "fetch_json", return_value=payload):
            rows, errors = MODULE.search_europe_pmc(
                object(), ["query"], 1, 25, 0, exclude_pmcids={"PMC_OLD"}, exclude_dois={"10.1000/same"}
            )
        self.assertEqual(rows, [])
        self.assertEqual(errors, [])

    def test_targeted_doi_resolution_preserves_category_and_missing_status(self) -> None:
        payload = {
            "resultList": {
                "result": [
                    {
                        "pmcid": "PMC_TARGET",
                        "doi": "10.1000/anthocyanin",
                        "title": "Target",
                        "journalTitle": "Test",
                    }
                ]
            }
        }
        targets = {
            "10.1000/anthocyanin": "anthocyanin",
            "10.1000/missing": "flavonoid",
        }
        with mock.patch.object(MODULE, "fetch_json", return_value=payload):
            articles, errors, resolution = MODULE.resolve_europe_pmc_dois(
                object(), targets, 25, 0, batch_size=20
            )
        self.assertEqual(errors, [])
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["primary_category"], "anthocyanin")
        statuses = {row["doi"]: row["status"] for row in resolution}
        self.assertEqual(statuses["10.1000/anthocyanin"], "complete_open_fulltext_resolved")
        self.assertEqual(statuses["10.1000/missing"], "blocked_no_europe_pmc_fulltext")

    def test_targeted_doi_resolution_marks_prior_doi_as_complete(self) -> None:
        targets = {"10.1000/prior": "phenolic_acid"}
        articles, errors, resolution = MODULE.resolve_europe_pmc_dois(
            object(), targets, 25, 0, exclude_dois={"10.1000/prior"}
        )
        self.assertEqual(articles, [])
        self.assertEqual(errors, [])
        self.assertEqual(resolution[0]["status"], "complete_open_fulltext_previously_harvested")

    def test_main_manifest_reports_commercial_existing_exclusions(self) -> None:
        xml = b"""
        <article><body><table-wrap id="T7"><table>
        <tr><th>Compound</th><th>Precursor [M-H]- m/z</th><th>Product ion (m/z)</th></tr>
        <tr><td>Rutin</td><td>609.146</td><td>301.035</td></tr>
        </table></table-wrap></body></article>
        """
        article = {
            "pmcid": "PMC9",
            "doi": "10.1000/main",
            "title": "Main",
            "journal": "Test",
            "year": "2025",
            "license": "CC BY 4.0",
            "query": "query",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing_path = root / "existing.csv"
            with existing_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["compound_name", "precursor_mz", "diagnostic_ms2", "source_doi"],
                )
                writer.writeheader()
                writer.writerow({
                    "compound_name": "Quercetin",
                    "precursor_mz": "301.035",
                    "diagnostic_ms2": "179.0;151.0",
                    "source_doi": "10.1000/curated",
                })
            out_dir = root / "out"
            argv = [
                str(SCRIPT), "--out-dir", str(out_dir), "--max-articles", "1",
                "--existing-evidence", str(existing_path), "--commercial-only", "--sleep-sec", "0",
            ]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(MODULE, "search_europe_pmc", return_value=([article], [])),
                mock.patch.object(MODULE, "fetch_bytes", return_value=xml),
            ):
                self.assertEqual(MODULE.main(), 0)
            manifest = json.loads((out_dir / "literature_ms_harvest_manifest.json").read_text())
            self.assertEqual(manifest["combined_ms_evidence_rows"], 1)
            self.assertEqual(manifest["commercial_existing_rows_excluded"], 1)
            self.assertEqual(manifest["existing_curated_rows_in_output"], 0)

    def test_same_directory_resume_is_idempotent(self) -> None:
        xml_rows = [
            b"<article><body><table-wrap id='T1'><table>"
            b"<tr><th>Compound</th><th>Precursor [M-H]- m/z</th><th>Product ions (m/z)</th></tr>"
            b"<tr><td>Rutin</td><td>609.146</td><td>301.035</td></tr>"
            b"</table></table-wrap></body></article>",
            b"<article><body><table-wrap id='T2'><table>"
            b"<tr><th>Compound</th><th>Precursor [M-H]- m/z</th><th>Product ions (m/z)</th></tr>"
            b"<tr><td>Quercetin</td><td>301.035</td><td>179.000</td></tr>"
            b"</table></table-wrap></body></article>",
        ]
        articles = [
            {"pmcid": "PMC_IDEMPOTENT_1", "doi": "10.1000/idempotent-1", "license": "CC BY 4.0"},
            {"pmcid": "PMC_IDEMPOTENT_2", "doi": "10.1000/idempotent-2", "license": "CC BY-NC 4.0"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing_path = root / "existing.csv"
            with existing_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["compound_name", "precursor_mz", "diagnostic_ms2", "source_doi"],
                )
                writer.writeheader()
                writer.writerow({
                    "compound_name": "Invalid existing row",
                    "precursor_mz": "100",
                    "diagnostic_ms2": "n/a",
                    "source_doi": "10.1000/idempotent-existing",
                })
            out_dir = root / "out"
            first_argv = [
                str(SCRIPT), "--out-dir", str(out_dir), "--max-articles", "2",
                "--existing-evidence", str(existing_path), "--commercial-only", "--sleep-sec", "0",
            ]
            with (
                mock.patch.object(sys, "argv", first_argv),
                mock.patch.object(MODULE, "search_europe_pmc", return_value=(articles, [])),
                mock.patch.object(MODULE, "fetch_bytes", side_effect=xml_rows),
            ):
                self.assertEqual(MODULE.main(), 0)

            evidence_path = out_dir / "literature_ms_evidence.csv"
            rejection_path = out_dir / "literature_ms_table_rejections.csv"
            article_path = out_dir / "open_fulltext_article_audit.csv"
            manifest_path = out_dir / "literature_ms_harvest_manifest.json"
            before_evidence = evidence_path.read_bytes()
            before_rejections = rejection_path.read_bytes()
            before_articles = article_path.read_bytes()
            before_manifest = json.loads(manifest_path.read_text())

            resume_argv = first_argv + ["--existing-harvest-dir", str(out_dir)]
            with (
                mock.patch.object(sys, "argv", resume_argv),
                mock.patch.object(
                    MODULE,
                    "search_europe_pmc",
                    side_effect=AssertionError("same-count resume must not search the network"),
                ),
            ):
                self.assertEqual(MODULE.main(), 0)

            after_manifest = json.loads(manifest_path.read_text())
            self.assertEqual(evidence_path.read_bytes(), before_evidence)
            self.assertEqual(rejection_path.read_bytes(), before_rejections)
            self.assertEqual(article_path.read_bytes(), before_articles)
            for field in (
                "open_fulltext_ms_rows_before_commercial_filter",
                "rowspan_continuation_groups_merged",
                "rowspan_continuation_rows_collapsed",
                "open_fulltext_ms_rows",
                "commercial_open_rows_excluded",
                "combined_ms_evidence_rows",
                "duplicate_evidence_rows_excluded",
            ):
                self.assertEqual(after_manifest[field], before_manifest[field])
            self.assertTrue(after_manifest["resumed_from_checkpoint"])
            with evidence_path.open(encoding="utf-8-sig", newline="") as handle:
                resumed_rows = list(csv.DictReader(handle))
            self.assertEqual(resumed_rows[0]["extraction_status"], "usable_precursor_and_ms2_extracted")


if __name__ == "__main__":
    unittest.main()
