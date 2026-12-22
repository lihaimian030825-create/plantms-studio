from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from plantms_agent.agent_core import SampleRequest
from plantms_agent.dad_guided_search import build_dad_guided_plan, select_catalog


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


class DadGuidedSearchTests(unittest.TestCase):
    def test_class_and_wavelength_selection_does_not_fall_back_to_other_classes(self) -> None:
        selected = select_catalog("POS", ["anthocyanins"], ["280"])
        self.assertEqual(selected, [])

    def test_missing_dad_file_is_an_explicit_blocked_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            summary = build_dad_guided_plan(
                {
                    "polarity": "POS",
                    "discovery_scope": "parallel",
                    "target_compound_classes": "anthocyanins",
                    "dad_wavelengths": "520",
                },
                out_dir,
            )
            self.assertEqual(summary["status"], "blocked_missing_input")
            self.assertEqual(summary["selected_wavelengths_nm"], [520])
            self.assertFalse(summary["dad_peak_audit_csv"])

    def test_every_selected_wavelength_is_retained_even_without_class_catalog_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dad = root / "dad.csv"
            dad.write_text(
                "rt_min,520 nm\n0,1\n1,20\n2,1\n",
                encoding="utf-8",
            )
            summary = build_dad_guided_plan(
                {
                    "polarity": "NEG",
                    "discovery_scope": "dad_targeted",
                    "target_compound_classes": "anthocyanins",
                    "dad_wavelengths": "520",
                    "dad_chromatogram": str(dad),
                },
                root / "out",
            )
            self.assertEqual(summary["status"], "complete_dad_guided_route")
            self.assertEqual(summary["selected_wavelengths_nm"], [520])
            self.assertEqual(summary["class_unmatched_selected_wavelengths_nm"], [520])
            peaks = read_csv(root / "out" / "dad_peak_audit.csv")
            self.assertEqual(peaks[0]["wavelength_nm"], "520")
            self.assertEqual(peaks[0]["target_class_ids"], "")

    def test_selected_wavelength_runs_peak_to_all_ms1_and_ms2_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dad = root / "dad.csv"
            dad.write_text(
                "rt_min,280 nm,520 nm\n"
                "0,1,1\n"
                "1,20,2\n"
                "2,1,20\n"
                "3,1,2\n"
                "4,1,1\n",
                encoding="utf-8",
            )
            features = root / "features.csv"
            features.write_text(
                "feature_id,rt_apex_min,mz\n"
                "F500,2.000,500.0000\n"
                "F600,2.050,600.0000\n"
                "F700,3.000,700.0000\n",
                encoding="utf-8",
            )
            mgf = root / "sample.mgf"
            mgf.write_text(
                "BEGIN IONS\nTITLE=F500 scan 1\nSCANS=1\nPEPMASS=500.0000\nRTINSECONDS=120.6\n100 50\nEND IONS\n"
                "BEGIN IONS\nTITLE=F500 scan 2\nSCANS=2\nPEPMASS=500.0020\nRTINSECONDS=121.2\n120 40\nEND IONS\n"
                "BEGIN IONS\nTITLE=F600 scan 3\nSCANS=3\nPEPMASS=600.0000\nRTINSECONDS=124.2\n130 30\nEND IONS\n"
                "BEGIN IONS\nTITLE=outside RT\nSCANS=4\nPEPMASS=700.0000\nRTINSECONDS=180\n140 20\nEND IONS\n",
                encoding="utf-8",
            )

            out_dir = root / "out"
            summary = build_dad_guided_plan(
                {
                    "polarity": "POS",
                    "discovery_scope": "dad_targeted",
                    "target_compound_classes": "anthocyanins",
                    "dad_wavelengths": "520",
                    "dad_chromatogram": str(dad),
                    "ms_feature_table": str(features),
                    "mgf": str(mgf),
                },
                out_dir,
            )

            self.assertEqual(summary["status"], "complete_dad_guided_route")
            self.assertEqual(summary["dad_peak_summary"]["peak_count"], 1)
            self.assertEqual(summary["dad_ms1_feature_link_summary"]["link_count"], 2)
            self.assertEqual(summary["dad_ms1_ms2_link_summary"]["ms2_link_count"], 3)

            peak_rows = read_csv(out_dir / "dad_peak_audit.csv")
            self.assertEqual({row["wavelength_nm"] for row in peak_rows}, {"520"})
            self.assertEqual(peak_rows[0]["target_class_ids"], "anthocyanins")

            ms1_rows = read_csv(out_dir / "dad_ms1_feature_link_audit.csv")
            self.assertEqual({row["feature_id"] for row in ms1_rows}, {"F500", "F600"})
            self.assertEqual({row["coeluting_ms1_count"] for row in ms1_rows}, {"2"})

            ms2_rows = read_csv(out_dir / "dad_ms1_ms2_link_audit.csv")
            self.assertEqual([row["ms2_scans"] for row in ms2_rows], ["1", "2", "3"])
            self.assertTrue(all(row["ms2_link_status"] == "dad_ms1_ms2_rt_mz_linked" for row in ms2_rows))

            persisted = json.loads((out_dir / "dad_guided_search_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(persisted["requested_target_classes"], ["anthocyanins"])

    def test_targeted_request_requires_wavelength_but_allows_background_wiff_extraction(self) -> None:
        request = SampleRequest(
            plant="citron",
            plant_part="peel",
            flower_state="nonflower",
            polarity="NEG",
            raw_file="sample.wiff",
            raw_scan_file="sample.wiff.scan",
            analysis_dir="analysis",
            discovery_scope="dad_targeted",
            target_compound_classes="hydroxycinnamic_acids",
        )
        problems = request.validate()
        self.assertIn("dad_wavelengths:required_for_dad_route", problems)
        self.assertNotIn("dad_chromatogram:required_for_dad_targeted", problems)

        request.dad_wavelengths = "280"
        self.assertNotIn("dad_wavelengths:required_for_dad_route", request.validate())


if __name__ == "__main__":
    unittest.main()
