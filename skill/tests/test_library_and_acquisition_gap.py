from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1]
LIBRARY = SKILL / "scripts" / "manage_spectral_library.py"
GAPS = SKILL / "scripts" / "build_ms2_acquisition_gap_list.py"
MASSBANK_INSTALLER = SKILL / "scripts" / "install_massbank_public_library.py"
MATCHER = SKILL / "scripts" / "match_public_mgf_library.py"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class LibraryAndAcquisitionGapTests(unittest.TestCase):
    def test_structure_name_index_merges_declared_isomer_family(self) -> None:
        spec = importlib.util.spec_from_file_location("plantms_public_matcher", MATCHER)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        spectra = [
            {"name": "Gallocatechin", "inchikey": "XMOCLSLCDHWDHP-UHFFFAOYSA-N"},
            {"name": "Epigallocatechin", "inchikey": "XMOCLSLCDHWDHP-UHFFFAOYSA-N"},
        ]
        index = module.structure_name_index(spectra)
        key = module.exact_structure_key(spectra[0])
        self.assertEqual(index[key], {"gallocatechin epigallocatechin"})

    def test_massbank_record_license_and_ms2_are_hard_gates(self) -> None:
        spec = importlib.util.spec_from_file_location("plantms_massbank_installer", MASSBANK_INSTALLER)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source = json.loads((SKILL / "resources" / "public_spectral_library_sources.json").read_text(encoding="utf-8"))["sources"][0]
        record = {
            "accession": "TEST-1",
            "license": "CC BY",
            "compound": {"names": ["Quercetin"], "classes": ["Flavonoid"], "formula": "C15H10O7"},
            "acquisition": {"instrument": "QTOF", "instrument_type": "LC-ESI-QTOF", "mass_spectrometry": {"ms_type": "MS2", "ion_mode": "NEGATIVE", "subtags": [{"subtag": "IONIZATION", "value": "ESI"}]}},
            "mass_spectrometry": {"focused_ion": [{"subtag": "PRECURSOR_M/Z", "value": "301.035"}, {"subtag": "PRECURSOR_TYPE", "value": "[M-H]-"}]},
            "peak": {"splash": "splash-test", "peak": {"values": [{"mz": 151.0, "rel": 999}, {"mz": 179.0, "rel": 500}, {"mz": 273.0, "rel": 250}]}},
        }
        status, normalized = module.evaluate_record(record, source)
        self.assertEqual(status, "accepted")
        self.assertEqual(normalized["name"], "Quercetin")
        record["license"] = "CC BY-NC"
        status, normalized = module.evaluate_record(record, source)
        self.assertEqual(status, "license_not_commercially_compatible")
        self.assertIsNone(normalized)

    def test_mgf_import_writes_versioned_hash_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "massbank.mgf"
            source.write_text(
                "BEGIN IONS\nNAME=Rutin\nPEPMASS=609.146\nIONMODE=NEGATIVE\n100 10\n200 20\n300 30\nEND IONS\n",
                encoding="utf-8",
            )
            source_manifest = root / "source_records.json"
            source_manifest.write_text('{"source":"MassBank"}', encoding="utf-8")
            attribution = root / "ATTRIBUTION.txt"
            attribution.write_text("MassBank attribution", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(LIBRARY), "--library-dir", str(root / "libraries"), "--out-dir", str(root / "out"),
                 "--import-files", str(source), "--source-name", "MassBank", "--version", "2026-07",
                 "--source-manifest", str(source_manifest), "--attribution-file", str(attribution)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = read_csv(root / "libraries" / "spectral_library_catalog.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source_name"], "MassBank")
            self.assertEqual(rows[0]["version"], "2026-07")
            self.assertEqual(rows[0]["usable_spectra"], "1")
            self.assertEqual(len(rows[0]["sha256"]), 64)
            self.assertTrue(Path(rows[0]["normalized_mgf"]).exists())
            self.assertTrue(Path(rows[0]["source_manifest"]).exists())
            self.assertTrue(Path(rows[0]["attribution_file"]).exists())
            duplicate = subprocess.run(
                [sys.executable, str(LIBRARY), "--library-dir", str(root / "libraries"), "--out-dir", str(root / "duplicate"),
                 "--import-files", str(source), "--source-name", "MassBank", "--version", "changed-label"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(duplicate.returncode, 0)
            duplicate_manifest = json.loads((root / "duplicate" / "spectral_library_import_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(duplicate_manifest["status"], "complete_duplicate_library_no_overwrite")
            self.assertEqual(read_csv(root / "libraries" / "spectral_library_catalog.csv")[0]["version"], "2026-07")

    def test_invalid_library_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "invalid.mgf"
            source.write_text("BEGIN IONS\nTITLE=no precursor\n100 1\nEND IONS\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(LIBRARY), "--library-dir", str(root / "libraries"), "--out-dir", str(root / "out"),
                 "--import-files", str(source)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            manifest = json.loads((root / "out" / "spectral_library_import_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "blocked_missing_or_invalid_library_input")
            self.assertEqual(manifest["imported_count"], 0)

    def test_acquisition_gap_excludes_usable_linked_ms2_and_ranks_area(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            features = root / "features.csv"
            links = root / "links.csv"
            features.write_text(
                "feature_id,mz,rt_apex_min,area,height,peak_shape\n"
                "F1,100.1,1.0,10,5,pass\nF2,200.2,2.0,1000,50,pass\nF3,300.3,3.0,100,20,pass\n",
                encoding="utf-8",
            )
            links.write_text(
                "feature_id,mgf_link_status,mgf_link_flags\n"
                "F1,linked_ms2,\nF2,no_ms2_link,no_mgf_ms2_match_by_rt_mz\nF3,weak_ms2_link,matched_ms2_too_few_fragments\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(GAPS), "--feature-table", str(features), "--feature-ms2-link-audit", str(links),
                 "--out-dir", str(root / "out"), "--polarity", "NEG", "--top-n", "1"],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(root / "out" / "ms2_acquisition_gap_list.csv")
            self.assertEqual([row["feature_id"] for row in rows], ["F2", "F3"])
            self.assertEqual(rows[0]["gap_type"], "missing_ms2")
            self.assertEqual(rows[1]["gap_type"], "weak_or_unusable_ms2")
            self.assertEqual(len(read_csv(root / "out" / "ms2_targeted_acquisition_top.csv")), 1)
            self.assertTrue(all(row["priority_interpretation"] == "acquisition_priority_not_identity_confidence" for row in rows))


if __name__ == "__main__":
    unittest.main()
