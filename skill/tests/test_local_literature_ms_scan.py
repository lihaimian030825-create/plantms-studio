from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "scan_local_literature_ms_tables.py"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class LocalLiteratureMsScanTests(unittest.TestCase):
    def test_html_batch_scan_admits_ms_rows_and_preserves_private_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            html = root / "paper.html"
            out = root / "private_library"
            html.write_text(
                """
                <html><head>
                  <meta name="citation_doi" content="10.1000/local-ms-table">
                  <meta name="citation_title" content="Traceable plant LC-MS table">
                  <meta name="citation_journal_title" content="Food Chemistry">
                  <meta name="citation_publication_date" content="2025-01-02">
                </head><body><table>
                  <caption>Phenolics detected in negative mode</caption>
                  <tr><th>Compound name</th><th>Ionization mode</th><th>Precursor m/z</th>
                      <th>MS2 fragments m/z</th><th>Formula</th><th>RT (min)</th></tr>
                  <tr><td>Quercetin hexoside isomer</td><td>Negative</td><td>463.0880</td>
                      <td>301.0350, 300.0270, 271.0240</td><td>C21H20O12</td><td>5.20</td></tr>
                  <tr><td>Missing fragments</td><td>Negative</td><td>500.1000</td>
                      <td>-</td><td></td><td>6.10</td></tr>
                </table></body></html>
                """,
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(html), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = json.loads((out / "literature_ms_scan_manifest.json").read_text(encoding="utf-8"))
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            rejected = read_csv(out / "private_literature_ms_rejections.csv")
            self.assertEqual(manifest["tables_scanned"], 1)
            self.assertEqual(manifest["accepted_rows_this_run"], 1)
            self.assertEqual(manifest["rejected_rows_this_run"], 1)
            self.assertEqual(rows[0]["doi"], "10.1000/local-ms-table")
            self.assertEqual(rows[0]["distribution_scope"], "user_private_local_only")
            self.assertEqual(rows[0]["bundled_distribution_allowed"], "false")
            self.assertEqual(rows[0]["diagnostic_ms2"], "301.035000;300.027000;271.024000")
            self.assertEqual(rejected[0]["reason"], "row_missing_numeric_ms2")

    def test_html_without_doi_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            html = root / "no-doi.html"
            out = root / "private_library"
            html.write_text(
                "<table><tr><th>Compound name</th><th>Precursor m/z</th><th>MS2</th></tr>"
                "<tr><td>Rutin</td><td>609.145</td><td>301.035</td></tr></table>",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(html), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = json.loads((out / "literature_ms_scan_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "usable_partial_no_admitted_ms_rows")
            self.assertEqual(read_csv(out / "private_literature_ms_evidence.csv"), [])
            self.assertEqual(
                read_csv(out / "private_literature_ms_rejections.csv")[0]["reason"],
                "article_missing_or_invalid_doi",
            )

    def test_oversized_rejection_text_is_bounded_without_changing_admission(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            html = root / "oversized-caption.html"
            out = root / "private_library"
            huge_caption = "oversized rejection audit text " * 20_000
            html.write_text(
                '<meta name="citation_doi" content="10.1000/oversized-rejection">'
                f"<table><caption>{huge_caption}</caption>"
                "<tr><th>Compound name</th><th>Precursor m/z</th><th>MS2</th></tr>"
                "<tr><td>Missing fragments</td><td>500.1000</td><td>-</td></tr></table>",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(html), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = json.loads((out / "literature_ms_scan_manifest.json").read_text(encoding="utf-8"))
            rejected = read_csv(out / "private_literature_ms_rejections.csv")
            self.assertEqual(manifest["accepted_rows_this_run"], 0)
            self.assertEqual(manifest["rejected_rows_this_run"], 1)
            self.assertEqual(rejected[0]["reason"], "row_missing_numeric_ms2")
            self.assertIn("TRUNCATED_REJECTION_VALUE", rejected[0]["table_caption"])
            self.assertLessEqual(len(rejected[0]["table_caption"]), 2_000)

    def test_oversized_accepted_caption_is_bounded_without_changing_ms_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            html = root / "oversized-accepted-caption.html"
            out = root / "private_library"
            huge_caption = "oversized accepted audit text " * 20_000
            html.write_text(
                '<meta name="citation_doi" content="10.1000/oversized-accepted">'
                f"<table><caption>{huge_caption}</caption>"
                "<tr><th>Compound name</th><th>Precursor m/z</th><th>MS2</th></tr>"
                "<tr><td>Rutin</td><td>609.145</td><td>301.035</td></tr></table>",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(html), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            self.assertEqual(rows[0]["compound_name"], "Rutin")
            self.assertEqual(rows[0]["precursor_mz"], "609.145000")
            self.assertEqual(rows[0]["diagnostic_ms2"], "301.035000")
            self.assertIn("TRUNCATED_REJECTION_VALUE", rows[0]["table_caption"])
            self.assertLessEqual(len(rows[0]["table_caption"]), 2_000)

    def test_normalization_manifest_limits_scan_to_current_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current = root / "current.html"
            stale = root / "stale.html"
            out = root / "private_library"
            row = (
                '<meta name="citation_doi" content="10.1000/current-output">'
                "<table><tr><th>Compound name</th><th>Precursor m/z</th><th>MS2</th></tr>"
                "<tr><td>Rutin</td><td>609.145</td><td>301.035</td></tr></table>"
            )
            current.write_text(row, encoding="utf-8")
            stale.write_text(row.replace("Rutin", "Stale duplicate"), encoding="utf-8")
            manifest = root / "normalization.json"
            manifest.write_text(json.dumps({"outputs": [str(current)]}), encoding="utf-8")
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--normalization-manifests",
                    str(manifest),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            scan_manifest = json.loads(
                (out / "literature_ms_scan_manifest.json").read_text(encoding="utf-8")
            )
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            self.assertEqual(scan_manifest["input_files"], 1)
            self.assertEqual([item["compound_name"] for item in rows], ["Rutin"])

    def test_article_manifest_limits_scan_to_current_html(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current = root / "current.html"
            stale = root / "stale.html"
            out = root / "private_library"
            row = (
                '<meta name="citation_doi" content="10.1000/current-article">'
                "<table><tr><th>Compound name</th><th>Precursor m/z</th><th>MS2</th></tr>"
                "<tr><td>Rutin</td><td>609.145</td><td>301.035</td></tr></table>"
            )
            current.write_text(row, encoding="utf-8")
            stale.write_text(row.replace("Rutin", "Stale duplicate"), encoding="utf-8")
            manifest = root / "articles.json"
            manifest.write_text(json.dumps([{"structured_html": str(current)}]), encoding="utf-8")
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--article-manifests",
                    str(manifest),
                    "--out-dir",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            scan_manifest = json.loads(
                (out / "literature_ms_scan_manifest.json").read_text(encoding="utf-8")
            )
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            self.assertEqual(scan_manifest["input_files"], 1)
            self.assertEqual([item["compound_name"] for item in rows], ["Rutin"])


if __name__ == "__main__":
    unittest.main()
