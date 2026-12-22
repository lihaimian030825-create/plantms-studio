from __future__ import annotations

import csv
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "skill" / "scripts" / "build_literature_search_index.py"
QUERY = ROOT / "skill" / "scripts" / "query_literature_search_index.py"


class LiteratureSearchIndexTests(unittest.TestCase):
    @staticmethod
    def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def test_four_field_gate_and_ms2_ranked_query(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / "evidence.csv"
            db = root / "literature.sqlite"
            result = root / "query.json"
            self.write_csv(
                evidence,
                [
                    {
                        "compound_name": "Rutin",
                        "precursor_mz": "609.1450",
                        "diagnostic_ms2": "301.035;300.027;271.024",
                        "doi": "10.1000/rutin",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "source_location": "Table 2 row 7",
                    },
                    {
                        "compound_name": "Other isobar",
                        "precursor_mz": "609.1454",
                        "diagnostic_ms2": "151.003;179.034",
                        "doi": "10.1000/other",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "source_location": "Table 1 row 2",
                    },
                    {
                        "compound_name": "Missing MS2",
                        "precursor_mz": "609.1450",
                        "diagnostic_ms2": "",
                        "doi": "10.1000/missing-ms2",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "source_location": "Table 9 row 1",
                    },
                    {
                        "compound_name": "Fragment above precursor",
                        "precursor_mz": "300.0000",
                        "diagnostic_ms2": "350.000",
                        "doi": "10.1000/not-product-ion",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "source_location": "Table 9 row 2",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(BUILD), "--evidence", str(evidence), "--out-db", str(db)],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = json.loads(db.with_suffix(".manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["source_rows_read"], 4)
            self.assertEqual(manifest["evidence_rows_indexed"], 2)
            self.assertEqual(manifest["rejected_rows"], 2)
            with closing(sqlite3.connect(db)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 2)

            subprocess.run(
                [
                    sys.executable,
                    str(QUERY),
                    "--db",
                    str(db),
                    "--precursor-mz",
                    "609.1451",
                    "--ms2",
                    "301.0348;271.0242",
                    "--polarity",
                    "NEG",
                    "--adduct",
                    "[M-H]-",
                    "--out",
                    str(result),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            payload = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(payload["matched_rows"], 1)
            self.assertEqual(payload["results"][0]["compound_name"], "Rutin")
            self.assertEqual(payload["results"][0]["doi"], "10.1000/rutin")
            self.assertEqual(payload["results"][0]["source_location"], "Table 2 row 7")
            self.assertEqual(payload["results"][0]["matched_ms2_count"], 2)


if __name__ == "__main__":
    unittest.main()
