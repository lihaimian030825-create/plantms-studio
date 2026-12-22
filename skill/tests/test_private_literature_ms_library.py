from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_private_literature_ms_library.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class PrivateLiteratureMsLibraryTests(unittest.TestCase):
    def test_builds_local_only_library_and_rejects_missing_ms2(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.csv"
            out = root / "private"
            write_csv(
                source,
                [
                    {
                        "compound_name": "Rutin",
                        "precursor_mz": "609.1440",
                        "diagnostic_ms2": "301;300;271;151",
                        "source_doi": "10.1016/j.foodchem.2018.10.056",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "formula": "C27H30O16",
                        "table_id": "t0005",
                        "table_row_index": "20",
                    },
                    {
                        "compound_name": "Missing fragments",
                        "precursor_mz": "200.0000",
                        "diagnostic_ms2": "",
                        "source_doi": "10.1016/j.foodchem.2018.10.056",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "formula": "",
                        "table_id": "t0005",
                        "table_row_index": "99",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(source), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            rejected = read_csv(out / "private_literature_ms_rejections.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rows[0]["distribution_scope"], "user_private_local_only")
            self.assertEqual(rows[0]["bundled_distribution_allowed"], "false")
            self.assertEqual(rows[0]["commercial_use_allowed"], "false")
            self.assertEqual(rows[0]["table_row_index"], "20")
            self.assertEqual(rejected[0]["reason"], "existing_row_missing_numeric_ms2")

    def test_repeated_import_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.csv"
            out = root / "private"
            write_csv(
                source,
                [{
                    "compound_name": "Caffeic acid",
                    "precursor_mz": "179.0359",
                    "diagnostic_ms2": "135;134;89",
                    "source_doi": "10.1016/j.foodchem.2018.10.056",
                    "ion_mode": "NEG",
                    "adduct": "[M-H]-",
                    "formula": "C9H8O4",
                }],
            )
            command = [sys.executable, str(SCRIPT), "--inputs", str(source), "--out-dir", str(out)]
            subprocess.run(command, check=True, capture_output=True, text=True)
            subprocess.run(command, check=True, capture_output=True, text=True)
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            manifest = json.loads((out / "private_literature_ms_library_manifest.json").read_text())
            self.assertEqual(len(rows), 1)
            self.assertEqual(manifest["total_private_evidence_rows"], 1)

    def test_separate_source_retention_times_are_not_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.csv"
            out = root / "private"
            write_csv(
                source,
                [
                    {
                        "compound_name": "Proanthocyanidin trimer",
                        "precursor_mz": "865.1987",
                        "diagnostic_ms2": "577;575;407;289",
                        "source_doi": "10.1016/j.foodchem.2018.10.056",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "formula": "C45H38O18",
                        "rt_min": "9.200",
                        "table_id": "t0005",
                        "table_row_index": "13",
                    },
                    {
                        "compound_name": "Proanthocyanidin trimer",
                        "precursor_mz": "865.1987",
                        "diagnostic_ms2": "577;575;407;289",
                        "source_doi": "10.1016/j.foodchem.2018.10.056",
                        "ion_mode": "NEG",
                        "adduct": "[M-H]-",
                        "formula": "C45H38O18",
                        "rt_min": "9.373",
                        "table_id": "t0005",
                        "table_row_index": "14",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--inputs", str(source), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            self.assertEqual(len(rows), 2)
            self.assertEqual({row["rt_min"] for row in rows}, {"9.200", "9.373"})

    def test_bundled_resource_output_is_blocked(self) -> None:
        blocked = ROOT / "skill" / "resources" / "private_test_output"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--inputs", str(__file__), "--out-dir", str(blocked)],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("blocked_private_library_output_inside_bundled_resources", result.stderr)
        self.assertFalse(blocked.exists())


if __name__ == "__main__":
    unittest.main()
