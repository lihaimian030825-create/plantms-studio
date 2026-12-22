from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_literature_ms_evidence_union.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class LiteratureMsEvidenceUnionTests(unittest.TestCase):
    def test_union_preserves_private_scope_and_separate_rt_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundled = root / "bundled.csv"
            private = root / "private.csv"
            out = root / "out"
            write_csv(
                bundled,
                [{"source_id": "PUBLIC1", "doi": "10.1000/public", "compound_name": "Rutin", "precursor_mz": "609.144"}],
            )
            write_csv(
                private,
                [
                    {
                        "doi": "10.1000/private",
                        "compound_name": "Proanthocyanidin trimer",
                        "precursor_mz": "865.1987",
                        "diagnostic_ms2": "577;575",
                        "rt_min": "9.200",
                        "table_id": "T1",
                        "table_row_index": "13",
                        "distribution_scope": "user_private_local_only",
                        "bundled_distribution_allowed": "false",
                    },
                    {
                        "doi": "10.1000/private",
                        "compound_name": "Proanthocyanidin trimer",
                        "precursor_mz": "865.1987",
                        "diagnostic_ms2": "577;575",
                        "rt_min": "9.373",
                        "table_id": "T1",
                        "table_row_index": "14",
                        "distribution_scope": "user_private_local_only",
                        "bundled_distribution_allowed": "false",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(SCRIPT), "--bundled", str(bundled), "--private", str(private), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = read_csv(out / "literature_ms_evidence_union.csv")
            manifest = json.loads((out / "literature_ms_evidence_union_manifest.json").read_text())
            self.assertEqual(len(rows), 3)
            self.assertEqual(manifest["private_rows_in_union"], 2)
            private_rows = [row for row in rows if row["distribution_scope"] == "user_private_local_only"]
            self.assertEqual({row["rt_min"] for row in private_rows}, {"9.200", "9.373"})

    def test_invalid_private_scope_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundled = root / "bundled.csv"
            private = root / "private.csv"
            write_csv(bundled, [{"source_id": "PUBLIC1", "doi": "10.1000/public"}])
            write_csv(private, [{"doi": "10.1000/private", "distribution_scope": "bundled"}])
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--bundled", str(bundled), "--private", str(private), "--out-dir", str(root / "out")],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("blocked_private_literature_scope_invalid", result.stderr)


if __name__ == "__main__":
    unittest.main()
