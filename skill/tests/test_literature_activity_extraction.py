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
    "extract_literature_activity_evidence",
    SCRIPTS / "extract_literature_activity_evidence.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


META = {
    "doi": "10.1000/activity-test",
    "pmcid": "PMC_ACTIVITY",
    "title": "Activity test",
    "journal": "Test Journal",
    "year": "2026",
    "fulltext_url": "https://example.test",
    "license": "CC BY 4.0",
    "commercial_use_allowed": "true",
}


class LiteratureActivityExtractionTests(unittest.TestCase):
    def test_extract_activity_is_not_assigned_from_extract_to_compound(self) -> None:
        grid = [
            ["Extract", "DPPH IC50 (ug/mL)", "ABTS inhibition (%)"],
            ["Leaf ethanol extract", "12.5 ± 0.4", "71.2 ± 1.1"],
        ]
        rows = MODULE.extract_activity_rows(META, "T1", "Antioxidant activity", grid)
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["activity_object"] for row in rows}, {"extract"})
        self.assertEqual({row["compound_id"] for row in rows}, {""})
        self.assertEqual({row["causal_claim_allowed"] for row in MODULE.evidence_links(rows, [])}, {"false"})

    def test_activity_parser_rejects_numeric_solvent_label(self) -> None:
        grid = [
            ["Sample", "DPPH IC50 (mg/mL)"],
            ["Crude extract", "EtOH (80%)"],
        ]
        self.assertEqual(MODULE.extract_activity_rows(META, "T1B", "DPPH activity", grid), [])

    def test_pure_compound_assay_can_link_to_compound(self) -> None:
        grid = [
            ["Compound", "alpha-glucosidase IC50 (uM)"],
            ["Quercetin", "4.2 ± 0.2"],
        ]
        rows = MODULE.extract_activity_rows(META, "T2", "Enzyme inhibitory activity", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["activity_object"], "compound")
        self.assertTrue(rows[0]["compound_id"].startswith("compound_"))
        self.assertEqual(rows[0]["linkage_level"], "direct_compound_assay")

    def test_caption_endpoint_matrix_keeps_sample_and_target_axes(self) -> None:
        grid = [
            ["Sample", "MCF7", "HT29"],
            ["Leaf extract", "12.5 ± 0.2", "18.1 ± 0.4"],
        ]
        rows = MODULE.extract_activity_rows(META, "T2B", "Cytotoxic activity (MTT IC50, ug/mL)", grid)
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["activity_subject"] for row in rows}, {"Leaf extract"})
        self.assertEqual({row["assay_target"] for row in rows}, {"MCF7", "HT29"})
        self.assertEqual({row["activity_object"] for row in rows}, {"extract"})

    def test_correlation_table_is_review_only(self) -> None:
        grid = [
            ["Variable", "DPPH", "ABTS"],
            ["TPC", "0.81", "0.74"],
        ]
        rows = MODULE.extract_activity_rows(META, "T2C", "Pearson correlation between TPC and DPPH", grid)
        self.assertEqual(rows, [])

    def test_extracts_compound_content_with_raw_and_model_fields(self) -> None:
        grid = [
            ["Compound", "Content (mg/g)"],
            ["Chlorogenic acid", "3.25 ± 0.10"],
        ]
        rows = MODULE.extract_content_rows(META, "T3", "Quantification of phenolic compounds", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content_value"], "3.25")
        self.assertEqual(rows[0]["content_unit_raw"].lower(), "mg/g")
        self.assertEqual(rows[0]["model_eligible"], "false")
        self.assertEqual(rows[0]["feature_vector_version"], "activity-content-v2")

    def test_multilevel_activity_headers_preserve_target_and_skip_r_squared(self) -> None:
        grid = [
            ["Antioxidants and Sample", "DPPH", "DPPH", "ABTS", "ABTS"],
            ["Antioxidants and Sample", "IC50", "r2", "IC50", "r2"],
            ["Pollen", "1.06 +/- 0.089", "0.9851", "0.933 +/- 0.015", "0.9894"],
        ]
        rows = MODULE.extract_activity_rows(
            META,
            "T_MULTI",
            "DPPH and ABTS scavenging assays at 40 ug/mL.",
            grid,
            "DPPH and ABTS scavenging assays. All values were measured in triplicate (n = 3).",
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["endpoint"] for row in rows}, {"dpph", "abts"})
        self.assertEqual({row["activity_value"] for row in rows}, {"1.06", "0.933"})
        self.assertEqual({row["replicate_count"] for row in rows}, {"3"})
        self.assertEqual({row["sample_concentration"] for row in rows}, {"40 ug/mL"})
        self.assertEqual({row["activity_unit_raw"] for row in rows}, {""})

    def test_multilevel_mic_matrix_preserves_microbe_targets(self) -> None:
        grid = [
            ["MIC (mg/mL)", "MIC (mg/mL)", "MIC (mg/mL)"],
            ["Microbial species", "E. coli", "C. albicans"],
            ["Samples", "E. coli", "C. albicans"],
            ["Leaf extract", "0.5", "0.125"],
            ["Ampicillin", "0.01", "0.02"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_MIC", "Antimicrobial activity", grid, "tested in three replicates (n = 3)")
        self.assertEqual(len(rows), 4)
        extract_rows = [row for row in rows if row["activity_subject"] == "Leaf extract"]
        self.assertEqual({row["assay_target"] for row in extract_rows}, {"E. coli", "C. albicans"})
        self.assertEqual({row["activity_unit_raw"] for row in extract_rows}, {"mg/mL"})
        self.assertEqual({row["activity_object"] for row in extract_rows}, {"extract"})
        control_rows = [row for row in rows if row["activity_subject"] == "Ampicillin"]
        self.assertEqual({row["is_reference_control"] for row in control_rows}, {"true"})

    def test_multicolumn_sample_identity_is_preserved_for_content(self) -> None:
        grid = [
            ["Samples", "Samples", "TPC (mg GAE/g DW)", "TFC (mg QE/g)"],
            ["Conventional extraction", "MFEC", "55.35 +/- 1.28", "4.36 +/- 0.27"],
        ]
        rows = MODULE.extract_content_rows(
            META,
            "T_CONTENT_MULTI",
            "Measurement of total phenolic and total flavonoid content.",
            grid,
            "mean +/- standard deviation (n = 3)",
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["sample_label"] for row in rows}, {"MFEC"})
        self.assertEqual({row["sample_context"] for row in rows}, {"Conventional extraction"})
        self.assertEqual({row["replicate_count"] for row in rows}, {"3"})

    def test_computational_docking_table_is_excluded(self) -> None:
        grid = [
            ["Compound", "IC50 (uM)"],
            ["Quercetin", "4.2"],
        ]
        rows = MODULE.extract_activity_rows(
            META,
            "T_DOCK",
            "Binding free energy and predicted inhibition constants from molecular docking",
            grid,
            "in silico molecular docking",
        )
        self.assertEqual(rows, [])

    def test_source_replay_audit_requires_exact_value_and_coordinates(self) -> None:
        grid = [
            ["Compound", "DPPH IC50 (uM)"],
            ["Quercetin", "4.2"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_REPLAY", "DPPH activity", grid, "DPPH activity")
        replay = MODULE.source_replay_rows(rows, [])
        self.assertEqual(len(replay), 1)
        self.assertEqual(replay[0]["replay_status"], "pass")

    def test_transposed_assay_table_uses_columns_as_activity_subjects(self) -> None:
        grid = [
            ["Assay", "IC50 (ug/mL)", "IC50 (ug/mL)", "IC50 (ug/mL)"],
            ["Assay", "MeOH", "AEH", "Trolox"],
            ["DPPH", "50.6", "9.7", "19.8"],
            ["ABTS", "45.6", "23.2", "15.5"],
        ]
        hints = {"meoh": "extract", "aeh": "fraction"}
        rows = MODULE.extract_activity_rows(
            META,
            "T_TRANSPOSED",
            "Antioxidant activities of extracts and fractions",
            grid,
            "MeOH, hydromethanolic extract; AEH, hydrolyzed ethyl acetate fraction.",
            hints,
        )
        self.assertEqual(len(rows), 6)
        self.assertEqual({row["activity_subject"] for row in rows}, {"MeOH", "AEH", "Trolox"})
        self.assertEqual({row["endpoint"] for row in rows}, {"dpph", "abts"})
        self.assertEqual({row["activity_object"] for row in rows if row["activity_subject"] == "MeOH"}, {"extract"})
        self.assertEqual(len({row["assay_id"] for row in rows}), len(rows))
        self.assertEqual({row["activity_object"] for row in rows if row["activity_subject"] == "AEH"}, {"fraction"})

    def test_transposed_mic_matrix_uses_rows_as_biological_targets(self) -> None:
        grid = [
            ["", "Salvia alpha", "Salvia alpha"],
            ["", "Infusion", "Ciprofloxacin"],
            ["", "MIC (ug/mL)", "MIC (ug/mL)"],
            ["S. aureus", "625", "0.5"],
            ["MRSA", "1250", "0.5"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_MIC_TRANSPOSED", "MIC values of Salvia extracts", grid, "")
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["assay_target"] for row in rows}, {"S. aureus", "MRSA"})
        self.assertEqual(
            {row["activity_subject"] for row in rows},
            {"Salvia alpha | Infusion", "Salvia alpha | Ciprofloxacin"},
        )
        self.assertEqual(
            {row["activity_object"] for row in rows if "Infusion" in row["activity_subject"]},
            {"extract"},
        )

    def test_fraction_axis_is_combined_into_sample_identity(self) -> None:
        grid = [
            ["Maturity", "DPPH IC50 (mg/mL)", "DPPH IC50 (mg/mL)"],
            ["Maturity", "Free", "Esterified"],
            ["MM", "0.63", "3.5"],
        ]
        rows = MODULE.extract_activity_rows(
            META,
            "T_FRACTION_AXIS",
            "Antioxidant activity of the four fractions",
            grid,
            "",
        )
        self.assertEqual({row["activity_subject"] for row in rows}, {"MM | Free", "MM | Esterified"})
        self.assertEqual({row["activity_object"] for row in rows}, {"fraction"})
        self.assertEqual({row["assay_target"] for row in rows}, {""})

    def test_repeated_control_subtable_is_extracted(self) -> None:
        grid = [
            ["Stage", "ORAC (umol TE/L)", "DPPH IC50 (mg/mL)"],
            ["Stage", "Free", "Free"],
            ["MM", "0.04", "0.63"],
            ["", "Positive control", "Positive control"],
            ["", "ORAC (umol TE/L)", "DPPH IC50 (mg/mL)"],
            ["", "Ascorbic acid", "BHT"],
            ["", "0.042", "7.36"],
        ]
        rows = MODULE.extract_activity_rows(
            META,
            "T_REPEAT",
            "Antioxidant activity of the four fractions",
            grid,
            "",
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            {row["activity_subject"] for row in rows},
            {"MM | Free", "Ascorbic acid", "BHT"},
        )

    def test_numeric_sample_code_in_second_header_row_is_not_data(self) -> None:
        grid = [
            ["Compound", "Content (ug/mL)", "Content (ug/mL)"],
            ["Compound", "Sa(R)", "3 Ma(T)"],
            ["Caffeic acid", "1.25", "2.50"],
        ]
        rows = MODULE.extract_content_rows(META, "T_NUMERIC_HEADER", "Compound quantification", grid, "")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["sample_label"] for row in rows}, {"Sa(R)", "3 Ma(T)"})
        self.assertEqual({row["analyte_name"] for row in rows}, {"Caffeic acid"})

    def test_sample_rows_and_compound_columns_form_compound_content_matrix(self) -> None:
        grid = [
            ["", "Protocatechuic acid", "Catechin"],
            ["S1", "43.8 +/- 0.88", "498.0 +/- 7.47"],
            ["S2", "14.9 +/- 0.31", "256.8 +/- 5.39"],
        ]
        rows = MODULE.extract_content_rows(
            META,
            "T_MATRIX",
            "Determination of phenolic compounds in samples (ug/g), mean +/- sd (n = 3).",
            grid,
            "",
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["sample_label"] for row in rows}, {"S1", "S2"})
        self.assertEqual({row["analyte_name"] for row in rows}, {"Protocatechuic acid", "Catechin"})
        self.assertEqual({row["content_metric"] for row in rows}, {"compound_content"})
        self.assertEqual({row["replicate_count"] for row in rows}, {"3"})

    def test_spaced_decimal_is_parsed_without_losing_decimal_places(self) -> None:
        value, relation, error = MODULE.parse_value("77. 09 +/- 0.0196")
        self.assertEqual((value, relation, error), ("77.09", "=", "0.0196"))

    def test_mic_mbc_pair_is_split_into_two_source_linked_records(self) -> None:
        grid = [
            ["Bacterial species", "Extract (mg/mL)"],
            ["Bacterial species", "MIC/MBC"],
            ["S. aureus", "2.5/5"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_PAIR", "MICs and MBCs of tested extracts", grid, "")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["endpoint"] for row in rows}, {"antibacterial_mic", "antibacterial_mbc"})
        self.assertEqual({row["activity_value"] for row in rows}, {"2.5", "5"})
        self.assertEqual({row["source_cell_raw"] for row in rows}, {"2.5/5"})
        self.assertEqual({row["source_replay_status"] for row in rows}, {"pass_pair_component"})

    def test_transposed_content_metric_uses_columns_as_samples(self) -> None:
        grid = [
            ["", "Bursa", "Kirsehir"],
            ["", "fruit", "leaf"],
            ["total phenolics (mg GAE/100 g)", "1701.7", "744.5"],
            ["DPPH (umol TE/100 g)", "11758.3", "3871.1"],
        ]
        rows = MODULE.extract_content_rows(META, "T_TRANSPOSED_CONTENT", "Antioxidant capacity", grid, "")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["sample_label"] for row in rows}, {"Bursa | fruit", "Kirsehir | leaf"})
        self.assertEqual({row["content_unit_raw"] for row in rows}, {"mg GAE/100 g"})

    def test_transposed_activity_without_assay_identity_header(self) -> None:
        grid = [
            ["", "IC50 (ug/mL)", "IC50 (ug/mL)"],
            ["", "SC", "SQ"],
            ["DPPH", "541.54", "343.48"],
            ["ABTS", "152.65", "97.58"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_NO_ID_HEADER", "Antioxidant activity", grid, "")
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["activity_subject"] for row in rows}, {"SC", "SQ"})
        self.assertEqual({row["endpoint"] for row in rows}, {"dpph", "abts"})

    def test_parameter_rows_do_not_turn_content_metrics_into_generic_activity(self) -> None:
        grid = [
            ["Parameters", "Values"],
            ["TPC (mg/g)", "97.68 +/- 1.07"],
            ["TFC (mg/g)", "113.06 +/- 0.62"],
            ["DPPH (mg Trolox Equi/g)", "12.4 +/- 0.3"],
            ["FRAP (mg Trolox Equi/g)", "8.1 +/- 0.2"],
        ]
        activities = MODULE.extract_activity_rows(META, "T_PARAMETER_ROWS", "Antioxidant activity", grid, "")
        contents = MODULE.extract_content_rows(META, "T_PARAMETER_ROWS", "Antioxidant activity", grid, "")
        self.assertEqual({row["endpoint"] for row in activities}, {"dpph", "frap"})
        self.assertEqual(len(contents), 2)

    def test_specific_enzyme_headers_beat_generic_ic50(self) -> None:
        grid = [
            ["Sample and Standard", "hCA II", "AChE", "alpha Amylase"],
            ["Pollen", "0.34", "0.01", "0.35"],
            ["Acarbose", "-", "-", "4.91"],
        ]
        rows = MODULE.extract_activity_rows(META, "T_ENZYME_HEADERS", "Enzyme inhibition (IC50: ug/mL)", grid, "")
        self.assertEqual({row["endpoint"] for row in rows}, {
            "carbonic_anhydrase_inhibition", "acetylcholinesterase_inhibition", "alpha_amylase_inhibition"
        })

    def test_sample_and_peak_number_are_both_identity_columns(self) -> None:
        grid = [
            ["Samples", "Peak Number", "Content (mg/mL)", "Content (mg/g)"],
            ["Standard", "1", "0.11", "-"],
            ["C-PLF", "1", "0.12", "14.42"],
        ]
        rows = MODULE.extract_content_rows(META, "T_PEAK_CONTENT", "Contents of flavonoids", grid, "")
        self.assertEqual(len(rows), 3)
        self.assertEqual({row["sample_label"] for row in rows}, {"Standard", "C-PLF"})
        self.assertEqual({row["analyte_name"] for row in rows}, {"1"})

    def test_inverse_mass_unit_and_special_antioxidant_endpoints(self) -> None:
        grid = [
            ["Part", "EI (uA V-1)", "AI50 (mg L-1)", "TPC (mg GAE g -1 d.w.)"],
            ["Peel", "11.63", "1.53", "0.67"],
        ]
        activities = MODULE.extract_activity_rows(META, "T_INVERSE", "Antioxidant properties of hydroethanolic extracts of fruit", grid, "")
        contents = MODULE.extract_content_rows(META, "T_INVERSE", "Antioxidant properties of hydroethanolic extracts of fruit", grid, "")
        self.assertEqual({row["endpoint"] for row in activities}, {"electrochemical_index", "antioxidant_index_50"})
        self.assertEqual({row["activity_object"] for row in activities}, {"extract"})
        self.assertEqual(len(contents), 1)

    def test_mic_table_is_not_misclassified_as_compound_content(self) -> None:
        grid = [
            ["Extract", "Minimal inhibitory concentration (MIC) (mg/mL)"],
            ["Leaf extract", "0.125"],
        ]
        self.assertEqual(MODULE.extract_content_rows(META, "T4", "Antimicrobial activity", grid), [])

    def test_completeness_blocks_image_only_table(self) -> None:
        root = ET.fromstring(
            "<article><body><sec><title>Materials and Methods</title></sec>"
            "<sec><title>Results</title></sec><table-wrap id='T1'><graphic/></table-wrap></body></article>"
        )
        row = MODULE.completeness_row(root, META, "hash")
        self.assertEqual(row["completeness_status"], "partial_blocked_image_table")
        self.assertEqual(row["image_table_count"], "1")

    def test_review_routing_does_not_spend_model_on_deterministic_exclusion(self) -> None:
        row = MODULE.review_row(META, "T_EXCLUDED", "Docking correlation", [["r2", "0.9"]],
                                "excluded_non_experimental_or_statistical_activity_table")
        self.assertEqual(row["primary_model"], "")
        self.assertEqual(row["review_status"], "closed_deterministic_exclusion")
        self.assertEqual(row["ai_may_admit_evidence"], "false")

    def test_large_review_table_escalates_to_terra_without_admission_power(self) -> None:
        grid = [[f"c{index}" for index in range(21)], ["1"] * 21]
        row = MODULE.review_row(META, "T_COMPLEX", "Activity", grid,
                                "activity_signal_without_admitted_structured_row")
        self.assertEqual(row["task_type"], "complex_table_review")
        self.assertEqual(row["primary_model"], "gpt-5.6-terra")
        self.assertEqual(row["fallback_model"], "gpt-5.6-sol")
        self.assertEqual(row["ai_may_admit_evidence"], "false")


if __name__ == "__main__":
    unittest.main()
