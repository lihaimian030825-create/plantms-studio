from __future__ import annotations

import csv
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
PUBCHEM = ROOT / "skill" / "scripts" / "build_pubchem_local_cache.py"
REFERENCE = ROOT / "skill" / "scripts" / "build_substance_reference_evidence.py"
LITERATURE = ROOT / "skill" / "scripts" / "search_candidate_literature.py"
LIBRARY_MATCH = ROOT / "skill" / "scripts" / "match_public_mgf_library.py"


def load_script(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class SubstanceReferencePipelineTests(unittest.TestCase):
    def test_pubchem_skips_unknown_and_restores_cached_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "identities.csv"
            cache = root / "cache.sqlite"
            out = root / "out"
            write_csv(
                source,
                [
                    {"feature_id": "F1", "assigned_conservative_name": "Rutin", "pubchem_cid": "5280805"},
                    {"feature_id": "F2", "assigned_conservative_name": "unknown MS2-linked chromatographic feature", "pubchem_cid": ""},
                    {"feature_id": "F3", "assigned_conservative_name": "quercetin hexoside isomer", "pubchem_cid": ""},
                ],
            )
            subprocess.run(
                [sys.executable, str(PUBCHEM), "--input-table", str(source), "--cache-db", str(cache), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            con = sqlite3.connect(cache)
            con.execute(
                "insert or replace into compounds(cid,title,molecular_formula,exact_mass,monoisotopic_mass,canonical_smiles,isomeric_smiles,iupac_name,synonyms_json,mass_spectrometry_json,last_query_utc,source) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("5280805", "Rutin", "C27H30O16", "610.15338", "610.15338", "", "", "", "[]", "{}", "now", "test"),
            )
            con.commit()
            con.close()
            subprocess.run(
                [sys.executable, str(PUBCHEM), "--input-table", str(source), "--cache-db", str(cache), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "pubchem_local_cache_hits.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["feature_id"], "F1")
            self.assertEqual(rows[0]["pubchem_title"], "Rutin")
            self.assertEqual(rows[0]["pubchem_formula"], "C27H30O16")

    def test_exact_name_without_entity_is_demoted_but_family_doi_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            identities = root / "identities.csv"
            pubchem = root / "pubchem.csv"
            literature = root / "literature.csv"
            out = root / "out"
            write_csv(
                identities,
                [
                    {"feature_id": "F1", "assigned_conservative_name": "Rutin", "identity_blockers": "-", "identity_evidence_confidence": "high_tentative_annotation"},
                    {"feature_id": "F2", "assigned_conservative_name": "Madeupol", "identity_blockers": "-", "identity_evidence_confidence": "high_tentative_annotation"},
                    {"feature_id": "F3", "assigned_conservative_name": "quercetin hexoside isomer", "identity_blockers": "-", "identity_evidence_confidence": "medium_review_annotation"},
                ],
            )
            write_csv(pubchem, [{"feature_id": "F1", "query_name": "Rutin", "pubchem_cid": "5280805", "pubchem_url": "https://pubchem.ncbi.nlm.nih.gov/compound/5280805"}])
            write_csv(literature, [{"feature_id": "F3", "candidate_name": "quercetin hexoside isomer", "doi": "10.1000/example", "doi_url": "https://doi.org/10.1000/example", "chemical_evidence_extracted": "false"}])
            subprocess.run(
                [sys.executable, str(REFERENCE), "--identities", str(identities), "--pubchem", str(pubchem), "--literature", str(literature), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = {row["feature_id"]: row for row in read_csv(out / "substance_reference_evidence.csv")}
            self.assertEqual(rows["F1"]["substance_reference_status"], "exact_entity_reference_supported")
            self.assertEqual(rows["F1"]["assigned_conservative_name"], "Rutin")
            self.assertEqual(rows["F2"]["substance_reference_status"], "exact_name_reference_missing_demoted")
            self.assertIn("isomer/family candidate", rows["F2"]["assigned_conservative_name"])
            self.assertIn("exact_name_missing_reference_entity", rows["F2"]["identity_blockers"])
            self.assertEqual(rows["F3"]["substance_reference_status"], "family_or_isomer_reference_discovery_only")
            summary = json.loads((out / "substance_reference_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["exact_names_missing_reference_demoted"], 1)

    def test_literature_offline_writes_explicit_optional_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidates = root / "candidates.csv"
            out = root / "out"
            write_csv(candidates, [{"feature_id": "F1", "assigned_conservative_name": "Rutin"}])
            subprocess.run(
                [sys.executable, str(LITERATURE), "--candidates", str(candidates), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = json.loads((out / "candidate_literature_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "not_used_optional_online_disabled")
            self.assertEqual(read_csv(out / "candidate_literature_matches.csv"), [])

    def test_feature_linked_literature_ms_evidence_is_exposed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            identities = root / "identities.csv"
            literature_ms = root / "literature_ms.csv"
            out = root / "out"
            write_csv(
                identities,
                [
                    {"feature_id": "F1", "assigned_conservative_name": "quercetin hexoside isomer"},
                    {"feature_id": "F2", "assigned_conservative_name": "quercetin hexoside isomer"},
                ],
            )
            write_csv(
                literature_ms,
                [{
                    "feature_id": "F1",
                    "candidate_name": "quercetin hexoside isomer",
                    "literature_compound": "quercetin hexoside isomer",
                    "literature_match_status": "strong_literature_ms_match",
                    "candidate_name_relation": "agreement",
                    "literature_evidence_score": "92.5",
                    "literature_precursor_mz": "463.088",
                    "precursor_ppm_error": "0.4",
                    "literature_precursor_strict_ppm_pass": "true",
                    "matched_fragments": "301.035~301;271.025~271",
                    "shared_fragment_count": "2",
                    "doi": "10.1000/ms-evidence",
                    "doi_url": "https://doi.org/10.1000/ms-evidence",
                    "title": "Traceable LC-MS/MS evidence",
                    "journal": "Food Chemistry",
                    "year": "2025",
                    "pmcid": "PMC123",
                    "fulltext_url": "https://example.test/fulltext.xml",
                    "source_location": "T2:row_7",
                    "table_id": "T2",
                    "table_row_index": "7",
                    "license": "CC BY 4.0",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "commercial_use_allowed": "true",
                    "distribution_scope": "user_private_local_only",
                    "bundled_distribution_allowed": "false",
                    "xml_sha256": "abc123",
                    "source_type": "open_full_text_table",
                    "literature_precursor_precision_class": "high_precision",
                    "literature_precursor_reported_precision_class": "high_precision",
                    "literature_precursor_decimal_places": "3",
                    "literature_precursor_cell_raw": "463.088",
                    "literature_precursor_precision_gate": "strong_partial_allowed",
                    "literature_precursor_precision_basis": "reported_decimal_places",
                    "chemical_evidence_extracted": "true",
                }],
            )
            subprocess.run(
                [
                    sys.executable,
                    str(REFERENCE),
                    "--identities",
                    str(identities),
                    "--literature-ms-matches",
                    str(literature_ms),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = {row["feature_id"]: row for row in read_csv(out / "substance_reference_evidence.csv")}
            row = rows["F1"]
            self.assertEqual(row["substance_literature_evidence_status"], "feature_linked_ms_evidence")
            self.assertEqual(row["substance_literature_tentative_name"], "quercetin hexoside isomer")
            self.assertEqual(
                row["substance_literature_identity_use"],
                "paper_tentative_candidate_not_confirmation",
            )
            self.assertEqual(row["substance_literature_title"], "Traceable LC-MS/MS evidence")
            self.assertEqual(row["substance_literature_shared_fragment_count"], "2")
            self.assertEqual(row["substance_literature_name_relation"], "agreement")
            self.assertEqual(row["substance_literature_source_location"], "T2:row_7")
            self.assertEqual(row["substance_literature_fulltext_url"], "https://example.test/fulltext.xml")
            self.assertEqual(row["substance_literature_commercial_use_allowed"], "true")
            self.assertEqual(row["substance_literature_distribution_scope"], "user_private_local_only")
            self.assertEqual(row["substance_literature_bundled_distribution_allowed"], "false")
            self.assertEqual(row["substance_literature_source_type"], "open_full_text_table")
            self.assertEqual(row["substance_literature_precursor_precision_class"], "high_precision")
            self.assertEqual(row["substance_literature_precursor_decimal_places"], "3")
            self.assertEqual(row["substance_literature_precursor_cell_raw"], "463.088")
            self.assertEqual(row["substance_literature_precursor_precision_gate"], "strong_partial_allowed")
            self.assertEqual(row["substance_literature_precursor_precision_basis"], "reported_decimal_places")
            self.assertEqual(row["substance_literature_precursor_strict_ppm_pass"], "true")
            self.assertIn("feature_linked_literature_ms_evidence", row["substance_reference_sources"])
            self.assertEqual(rows["F2"]["substance_literature_evidence_status"], "missing")

    def test_high_precision_literature_match_is_not_hidden_by_higher_scoring_review_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            identities = root / "identities.csv"
            literature_ms = root / "literature_ms.csv"
            out = root / "out"
            write_csv(
                identities,
                [{"feature_id": "F1", "assigned_conservative_name": "quercetin hexoside isomer"}],
            )
            common = {
                "feature_id": "F1",
                "candidate_name": "quercetin hexoside isomer",
                "literature_precursor_mz": "463.088",
                "shared_fragment_count": "2",
                "chemical_evidence_extracted": "true",
            }
            write_csv(
                literature_ms,
                [
                    {
                        **common,
                        "literature_compound": "low precision review candidate",
                        "literature_match_status": "literature_ms_match_low_precision_screening_only",
                        "literature_evidence_score": "99.0",
                        "literature_precursor_precision_class": "low_precision_screening_only",
                        "literature_precursor_precision_gate": "review_only",
                        "doi": "10.1000/low-review",
                    },
                    {
                        **common,
                        "literature_compound": "high precision supported candidate",
                        "literature_match_status": "strong_literature_ms_match",
                        "literature_evidence_score": "80.0",
                        "literature_precursor_precision_class": "high_precision",
                        "literature_precursor_precision_gate": "strong_partial_allowed",
                        "doi": "10.1000/high-precision",
                    },
                ],
            )
            subprocess.run(
                [
                    sys.executable,
                    str(REFERENCE),
                    "--identities",
                    str(identities),
                    "--literature-ms-matches",
                    str(literature_ms),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            row = read_csv(out / "substance_reference_evidence.csv")[0]
            self.assertEqual(row["substance_literature_doi"], "10.1000/high-precision")
            self.assertEqual(row["substance_literature_match_status"], "strong_literature_ms_match")
            self.assertEqual(row["substance_literature_precursor_precision_gate"], "strong_partial_allowed")
            self.assertEqual(row["substance_reference_status"], "family_or_isomer_reference_supported")

    def test_custom_threshold_match_is_visible_but_never_name_bearing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            identities = root / "identities.csv"
            literature_ms = root / "literature_ms.csv"
            out = root / "out"
            write_csv(
                identities,
                [{"feature_id": "F1", "assigned_conservative_name": "independent flavonoid family"}],
            )
            write_csv(
                literature_ms,
                [{
                    "feature_id": "F1",
                    "candidate_name": "independent flavonoid family",
                    "literature_compound": "Rutin",
                    "literature_match_status": "custom_threshold_literature_screening_only",
                    "literature_evidence_score": "90.0",
                    "literature_precursor_precision_class": "high_precision",
                    "literature_precursor_precision_gate": "strong_partial_allowed",
                    "literature_ms1_match_mode": "leading_three",
                    "literature_ms1_match_value": "3",
                    "literature_ms2_match_mode": "leading_three",
                    "literature_ms2_match_value": "3",
                    "literature_custom_threshold_screening_only": "true",
                    "matched_fragments": "301.9870~301.1230;271.9990~271.1110",
                    "shared_fragment_count": "2",
                    "fragment_coverage": "0.667",
                    "doi": "10.1000/custom-screening",
                    "chemical_evidence_extracted": "true",
                }],
            )
            subprocess.run(
                [
                    sys.executable,
                    str(REFERENCE),
                    "--identities",
                    str(identities),
                    "--literature-ms-matches",
                    str(literature_ms),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            row = read_csv(out / "substance_reference_evidence.csv")[0]
            self.assertEqual(row["substance_literature_candidate"], "Rutin")
            self.assertEqual(row["substance_literature_tentative_name"], "")
            self.assertEqual(
                row["substance_literature_identity_use"],
                "custom_threshold_screening_only_not_name_bearing",
            )
            self.assertEqual(
                row["substance_literature_evidence_status"],
                "feature_linked_custom_threshold_screening_only",
            )
            self.assertEqual(row["substance_literature_ms2_match_mode"], "leading_three")
            self.assertEqual(row["substance_literature_fragment_coverage"], "0.667")
            self.assertIn(
                "feature_linked_literature_custom_threshold_screening",
                row["substance_reference_sources"],
            )

    def test_literature_network_failure_lands_blocked_manifest(self) -> None:
        module = load_script(LITERATURE, "plantms_literature_failure_test")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidates = root / "candidates.csv"
            out = root / "out"
            write_csv(candidates, [{"feature_id": "F1", "assigned_conservative_name": "Rutin"}])
            argv = [str(LITERATURE), "--candidates", str(candidates), "--out-dir", str(out), "--online", "--sleep-sec", "0"]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(module, "fetch_crossref", side_effect=TimeoutError):
                self.assertEqual(module.main(), 0)
            manifest = json.loads((out / "candidate_literature_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "blocked_external_source_unavailable")
            self.assertEqual(manifest["query_errors"], [{"candidate_name": "Rutin", "error": "TimeoutError"}])

    def test_literature_deduplicates_doi_per_candidate(self) -> None:
        module = load_script(LITERATURE, "plantms_literature_dedup_test")
        item = {
            "DOI": "10.1000/DUPLICATE",
            "title": ["Rutin LC-MS/MS"],
            "container-title": ["Test Journal"],
            "published": {"date-parts": [[2024]]},
            "URL": "https://doi.org/10.1000/duplicate",
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            candidates = root / "candidates.csv"
            out = root / "out"
            write_csv(candidates, [{"feature_id": "F1", "assigned_conservative_name": "Rutin"}])
            argv = [str(LITERATURE), "--candidates", str(candidates), "--out-dir", str(out), "--online", "--sleep-sec", "0"]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(module, "fetch_crossref", return_value=[item, dict(item)]):
                self.assertEqual(module.main(), 0)
            rows = read_csv(out / "candidate_literature_matches.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["doi"], "10.1000/duplicate")
            self.assertEqual(rows[0]["feature_id"], "F1")

    def test_public_library_match_preserves_feature_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            library = root / "library.mgf"
            out = root / "out"
            write_csv(
                features,
                [{
                    "feature_id": "FEATURE_STABLE_001",
                    "precursor_mz": "300.0000",
                    "rt_min": "2.50",
                    "polarity": "POS",
                    "top_ms2_fragments": "100:100;150:80;200:60",
                    "area": "10000",
                }],
            )
            library.write_text(
                "BEGIN IONS\nNAME=Reference compound\nPEPMASS=300.0000\nIONMODE=POSITIVE\n"
                "100 100\n150 80\n200 60\nEND IONS\n",
                encoding="utf-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    str(LIBRARY_MATCH),
                    "--features",
                    str(features),
                    "--libraries",
                    str(library),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "public_library_feature_matches.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["feature_id"], "FEATURE_STABLE_001")
            self.assertEqual(rows[0]["library_compound"], "Reference compound")
            self.assertEqual(rows[0]["shared_bins"], "3")
            manifest = json.loads((out / "public_library_match_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["features_with_public_library_match"], 1)

    def test_public_library_polarity_is_a_hard_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            library = root / "library.mgf"
            out = root / "out"
            write_csv(features, [{
                "feature_id": "F1", "precursor_mz": "300", "polarity": "POS",
                "top_ms2_fragments": "100:100;150:80;200:60",
            }])
            library.write_text(
                "BEGIN IONS\nNAME=Wrong polarity\nPEPMASS=300\nIONMODE=NEGATIVE\n100 100\n150 80\n200 60\nEND IONS\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(LIBRARY_MATCH), "--features", str(features), "--libraries", str(library), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(read_csv(out / "public_library_feature_matches.csv"), [])
            rejected = read_csv(out / "public_library_unknown_rejections.csv")
            self.assertEqual(rejected[0]["rejection_reason"], "no_precursor_polarity_adduct_candidate")

    def test_public_library_decoy_competition_rejects_ambiguous_spectrum(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            library = root / "library.mgf"
            out = root / "out"
            write_csv(features, [{
                "feature_id": "F1", "precursor_mz": "300", "polarity": "POS",
                "top_ms2_fragments": "100:100;150:100;200:100;107.137:100;159.310:100;211.483:100",
            }])
            library.write_text(
                "BEGIN IONS\nNAME=Ambiguous\nPEPMASS=300\nIONMODE=POSITIVE\n100 100\n150 100\n200 100\nEND IONS\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(LIBRARY_MATCH), "--features", str(features), "--libraries", str(library), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(read_csv(out / "public_library_feature_matches.csv"), [])
            rejected = read_csv(out / "public_library_unknown_rejections.csv")
            self.assertEqual(rejected[0]["rejection_reason"], "empirical_decoy_competition_failed")


if __name__ == "__main__":
    unittest.main()

