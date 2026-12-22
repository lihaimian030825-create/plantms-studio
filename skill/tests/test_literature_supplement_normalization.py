from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NORMALIZER = ROOT / "skill" / "scripts" / "normalize_literature_supplements.py"
SCANNER = ROOT / "skill" / "scripts" / "scan_local_literature_ms_tables.py"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class LiteratureSupplementNormalizationTests(unittest.TestCase):
    def test_docx_and_xlsx_inherit_article_doi_and_pass_four_field_gate(self) -> None:
        from docx import Document
        from openpyxl import Workbook

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            docx_path = root / "mmc1.docx"
            document = Document()
            table = document.add_table(rows=2, cols=3)
            table.rows[0].cells[0].text = "Compound name"
            table.rows[0].cells[1].text = "Precursor m/z"
            table.rows[0].cells[2].text = "MS2 product ions"
            table.rows[1].cells[0].text = "Rutin"
            table.rows[1].cells[1].text = "609.1450"
            table.rows[1].cells[2].text = "301.0350;179.0340"
            document.save(docx_path)

            xlsx_path = root / "mmc2.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "LC-MS"
            sheet.append(["Compound name", "Precursor m/z", "MS2 product ions"])
            sheet.append(["Caffeic acid", 179.0350, "135.0440;89.0380"])
            workbook.save(xlsx_path)

            manifest = root / "downloads.json"
            manifest.write_text(
                json.dumps(
                    [
                        {"doi": "10.1000/docx-ms", "paper_title": "DOCX study", "journal": "Food Chemistry", "local_path": str(docx_path)},
                        {"doi": "10.1000/xlsx-ms", "paper_title": "XLSX study", "journal": "Food Chemistry", "local_path": str(xlsx_path)},
                    ]
                ),
                encoding="utf-8",
            )
            normalized = root / "normalized"
            subprocess.run([sys.executable, str(NORMALIZER), "--manifest", str(manifest), "--out-dir", str(normalized)], check=True)
            normalized_manifest = json.loads((normalized / "supplement_normalization_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(normalized_manifest["structured_files"], 2)
            self.assertEqual(normalized_manifest["tables_found"], 2)

            private = root / "private_library"
            subprocess.run(
                [sys.executable, str(SCANNER), "--inputs", *normalized_manifest["outputs"], "--out-dir", str(private)],
                check=True,
            )
            rows = read_csv(private / "private_literature_ms_evidence.csv")
            self.assertEqual({row["doi"] for row in rows}, {"10.1000/docx-ms", "10.1000/xlsx-ms"})
            self.assertEqual({row["compound_name"] for row in rows}, {"Rutin", "Caffeic acid"})
            self.assertTrue(all(row["distribution_scope"] == "user_private_local_only" for row in rows))


if __name__ == "__main__":
    unittest.main()
