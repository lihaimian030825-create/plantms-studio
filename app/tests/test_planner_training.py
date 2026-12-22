from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from plantms_agent.planner_training import export_training_examples


class PlannerTrainingTests(unittest.TestCase):
    def test_export_joins_decision_with_expert_feedback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decisions = root / "runs" / "r1" / "planner_decisions"
            decisions.mkdir(parents=True)
            decision = {
                "decision_id": "d1",
                "run_status": "blocked",
                "current_stage": "raw_conversion",
                "completed_stages": ["sample_intake"],
                "evidence_gaps": ["blocked_missing_artifact"],
                "blockers": ["blocked_missing_artifact"],
                "recommended_action": "retry_current_route",
                "planned_step": "raw_conversion",
                "target_scripts": ["convert_raw_dual_route.py"],
                "expected_artifacts": ["conversion_manifest.json"],
                "stop_conditions": ["raw_qa_failed"],
                "allowed_actions_at_decision": ["retry_current_route"],
            }
            (decisions / "d1.json").write_text(json.dumps(decision), encoding="utf-8")
            feedback = root / "planner_feedback.jsonl"
            feedback.write_text(
                json.dumps({"decision_id": "d1", "outcome": "accepted", "note": ""}) + "\n",
                encoding="utf-8",
            )
            output = root / "training.jsonl"
            summary = export_training_examples(root / "runs", feedback, output)
            self.assertEqual(summary["exported_examples"], 1)
            row = json.loads(output.read_text(encoding="utf-8").strip())
            self.assertEqual(row["correct_action"], "retry_current_route")
            self.assertIn("run_full_pipeline", row["forbidden_actions"])


if __name__ == "__main__":
    unittest.main()
