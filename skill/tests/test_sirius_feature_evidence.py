from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "merge_sirius_feature_evidence.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class SiriusFeatureEvidenceTests(unittest.TestCase):
    def test_merges_only_current_feature_mz_rt_matches(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            feature_table = root / "features.csv"
            summary_dir = root / "summary"
            out_dir = root / "out"
            write_csv(
                feature_table,
                [
                    {"feature_id": "F1", "precursor_mz": "301.0350", "rt_min": "5.000"},
                    {"feature_id": "F2", "precursor_mz": "463.0880", "rt_min": "7.000"},
                ],
            )
            write_csv(
                summary_dir / "formula_identifications.csv",
                [
                    {
                        "formulaRank": "1", "molecularFormula": "C15H10O7", "adduct": "[M-H]-",
                        "SiriusScoreNormalized": "0.91", "ZodiacScore": "0.8", "explainedIntensity": "0.85",
                        "massErrorPrecursor(ppm)": "1.2", "ionMass": "301.0351",
                        "retentionTimeInMinutes": "5.01", "mappingFeatureId": "F1",
                    },
                    {
                        "formulaRank": "1", "molecularFormula": "C21H20O12", "adduct": "[M-H]-",
                        "SiriusScoreNormalized": "0.88", "ZodiacScore": "0.7", "explainedIntensity": "0.80",
                        "massErrorPrecursor(ppm)": "0.9", "ionMass": "463.0881",
                        "retentionTimeInMinutes": "9.50", "mappingFeatureId": "F2",
                    },
                ],
            )
            write_csv(
                summary_dir / "structure_identifications.csv",
                [{
                    "structurePerIdRank": "1", "formulaRank": "1", "ConfidenceScoreExact": "0.63",
                    "ConfidenceScoreApproximate": "0.72", "CSI:FingerIDScore": "-12.1",
                    "molecularFormula": "C15H10O7", "name": "quercetin", "InChIkey2D": "REF",
                    "smiles": "O=c1cc", "pubchemids": "5280343", "mappingFeatureId": "F1",
                }],
            )
            write_csv(
                summary_dir / "canopus_formula_summary.csv",
                [{
                    "formulaRank": "1", "molecularFormula": "C15H10O7", "NPC#pathway": "Shikimates and Phenylpropanoids",
                    "NPC#pathway Probability": "0.98", "NPC#superclass": "Flavonoids", "NPC#superclass Probability": "0.95",
                    "NPC#class": "Flavonols", "NPC#class Probability": "0.90", "ClassyFire#superclass": "Phenylpropanoids",
                    "ClassyFire#class": "Flavonoids", "ClassyFire#subclass": "Flavonols", "mappingFeatureId": "F1",
                }],
            )

            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--feature-table", str(feature_table), "--summary-dir", str(summary_dir), "--out-dir", str(out_dir)],
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            rows = read_csv(out_dir / "sirius_feature_evidence.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["feature_id"], "F1")
            self.assertEqual(rows[0]["sirius_formula"], "C15H10O7")
            self.assertEqual(rows[0]["sirius_structure"], "quercetin")
            self.assertEqual(rows[0]["sirius_canopus_class"], "Flavonols")
            self.assertEqual(rows[0]["sirius_evidence_scope"], "formula+class+structure")
            rejected = read_csv(out_dir / "sirius_feature_mapping_rejected.csv")
            self.assertEqual(rejected[0]["mappingFeatureId"], "F2")
            self.assertIn("current_feature_rt_mismatch", rejected[0]["rejection_reasons"])
            summary = json.loads((out_dir / "sirius_feature_evidence_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["strict_current_feature_rows"], 1)
            self.assertEqual(summary["confirmed_level1_rows"], 0)


if __name__ == "__main__":
    unittest.main()
