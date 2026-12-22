from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_script_value_audit.py"


class ScriptValueAuditTests(unittest.TestCase):
    def test_runtime_artifact_and_benchmark_value_are_separated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "skill"
            scripts = skill / "scripts"
            references = skill / "references"
            scripts.mkdir(parents=True)
            references.mkdir()
            (skill / "SKILL.md").write_text("Use core_step.py.\n", encoding="utf-8")
            (scripts / "run_final_lcmsms_pipeline.py").write_text("# core_step.py\n", encoding="utf-8")
            (scripts / "core_step.py").write_text("print('ok')\n", encoding="utf-8")
            (scripts / "unused_step.py").write_text("print('unused')\n", encoding="utf-8")

            step1 = root / "step1"
            step2 = root / "step2"
            step1.mkdir()
            step2.mkdir()
            artifact = step1 / "features.csv"
            artifact.write_text("feature_id\nF1\n", encoding="utf-8")
            final = step2 / "final.csv"
            final.write_text("feature_id\nF1\n", encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "analysis_dir": str(root / "analysis"),
                        "steps": [
                            {
                                "step": "feature",
                                "status": "pass",
                                "command": [sys.executable, str(scripts / "core_step.py"), "--out-file", str(artifact)],
                            },
                            {
                                "step": "report",
                                "status": "pass",
                                "command": [sys.executable, str(scripts / "run_final_lcmsms_pipeline.py"), "--input", str(artifact), "--out-dir", str(step2)],
                            },
                        ],
                        "outputs": {"final": str(final)},
                        "landing_ledger": [{"path": str(final)}],
                    }
                ),
                encoding="utf-8",
            )
            benchmark = root / "benchmark.json"
            benchmark.write_text(
                json.dumps(
                    {
                        "targets_total": 29,
                        "openms_peak_detected": 26,
                        "strict_same_peak_ms1_ms2": 23,
                        "targeted_eic_rescue": 3,
                        "independent_exact_name_match": 3,
                        "independent_family_match": 3,
                        "post_manual_exact_name_visible": 28,
                    }
                ),
                encoding="utf-8",
            )
            out = root / "out"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--skill-dir",
                    str(skill),
                    "--project-dir",
                    str(root),
                    "--final-manifest",
                    str(manifest),
                    "--benchmark-summary",
                    str(benchmark),
                    "--out-dir",
                    str(out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            with (out / "script_runtime_value_audit.csv").open(newline="", encoding="utf-8-sig") as handle:
                rows = {row["script"]: row for row in csv.DictReader(handle)}
            self.assertEqual(rows["core_step.py"]["runtime_value_status"], "runtime_proven_downstream_value")
            self.assertEqual(rows["unused_step.py"]["archive_evidence_sufficient"], "no")
            self.assertNotEqual(rows["unused_step.py"]["recommended_action"], "archive_candidate_after_regression_test")
            with (out / "module_accuracy_contribution.csv").open(newline="", encoding="utf-8-sig") as handle:
                contributions = {row["stage"]: row for row in csv.DictReader(handle)}
            self.assertEqual(contributions["feature_detection"]["output_targets"], "26")
            self.assertEqual(contributions["independent_identity_naming"]["stage_loss"], "20")
            summary = json.loads((out / "script_runtime_value_summary.json").read_text(encoding="utf-8"))
            self.assertFalse(summary["automatic_archive_allowed"])

    def test_same_raw_file_with_different_slashes_counts_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "skill"
            scripts = skill / "scripts"
            (skill / "references").mkdir(parents=True)
            scripts.mkdir()
            (skill / "SKILL.md").write_text("", encoding="utf-8")
            (scripts / "run_final_lcmsms_pipeline.py").write_text("", encoding="utf-8")
            records: list[Path] = []
            for index, raw in enumerate(["C:/data/sample.wiff", "C:\\data\\sample.wiff"]):
                record = root / f"run_{index}.json"
                record.write_text(json.dumps({"request": {"raw_file": raw}, "commands": []}), encoding="utf-8")
                records.append(record)
            out = root / "out"
            command = [
                sys.executable,
                str(SCRIPT),
                "--skill-dir",
                str(skill),
                "--project-dir",
                str(root),
                "--run-record",
                str(records[0]),
                "--run-record",
                str(records[1]),
                "--out-dir",
                str(out),
            ]
            result = subprocess.run(command, text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            summary = json.loads((out / "script_runtime_value_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["observed_dataset_count"], 1)
            self.assertFalse(summary["automatic_archive_allowed"])


if __name__ == "__main__":
    unittest.main()
