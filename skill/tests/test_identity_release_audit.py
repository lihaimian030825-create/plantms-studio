from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "build_identity_release_audit.py"


class IdentityReleaseAuditTests(unittest.TestCase):
    def test_failed_recall_requires_fail_closed_policy(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            benchmark = root / "benchmark.json"
            policy = root / "policy.json"
            benchmark.write_text(json.dumps({
                "status": "blocked_public_spectral_layer_blind_benchmark",
                "results": {"blind": {"precision": 1.0, "recall": 0.15, "unknown_rejection_rate": 1.0}},
            }), encoding="utf-8")
            policy.write_text(json.dumps({
                "thresholds_frozen": False,
                "exact_name_promotion_enabled": False,
                "release_gate": {
                    "minimum_precision": 0.9,
                    "minimum_recall": 0.25,
                    "observed_blind_precision": 1.0,
                    "observed_blind_recall": 0.15,
                    "observed_unknown_rejection_rate": 1.0,
                },
            }), encoding="utf-8")
            out_dir = root / "out"
            subprocess.run([sys.executable, str(SCRIPT), "--public-benchmark", str(benchmark), "--release-policy", str(policy), "--out-dir", str(out_dir)], check=True)
            report = json.loads((out_dir / "identity_release_accuracy_report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["policy_consistent_with_benchmark"])
            self.assertEqual(report["manual_29_target_peak_rt_ms1_ms2_layer"]["status"], "not_available_current_artifact")


if __name__ == "__main__":
    unittest.main()
