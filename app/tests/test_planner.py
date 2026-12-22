from __future__ import annotations

import json
import unittest
from pathlib import Path

from plantms_agent.planner import STAGE_BY_KEY, derive_planner_state


class PlannerTests(unittest.TestCase):
    def test_fixed_route_cases_match_policy(self) -> None:
        cases_path = Path(__file__).resolve().parents[1] / "evals" / "planner_routes.jsonl"
        for line in cases_path.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            state = derive_planner_state(case.get("record"))
            self.assertEqual(state.current_stage, case["expected_stage"], case["case_id"])
            self.assertEqual(list(state.allowed_actions), case["expected_actions"], case["case_id"])

    def test_blocked_final_route_cannot_skip_to_new_full_run(self) -> None:
        record = {
            "run_id": "blocked-final",
            "status": "blocked",
            "request": {
                "plant": "citron",
                "plant_part": "peel",
                "flower_state": "nonflower",
                "polarity": "NEG",
                "raw_file": "sample.wiff",
                "raw_scan_file": "sample.wiff.scan",
                "analysis_dir": "analysis",
                "run_mode": "final_pipeline",
            },
            "artifacts": {
                "lcmsms_agent_state": "state.json",
                "strict_entry_gate_manifest": "gate.json",
                "analysis_route": "route.json",
            },
        }
        state = derive_planner_state(record)
        self.assertEqual(state.allowed_actions, ("run_raw_conversion",))
        self.assertNotIn("run_full_pipeline", state.allowed_actions)

    def test_identity_event_cannot_skip_missing_peak_stages(self) -> None:
        record = {
            "run_id": "out-of-order",
            "status": "blocked",
            "request": {
                "plant": "citron",
                "plant_part": "peel",
                "flower_state": "nonflower",
                "polarity": "NEG",
                "raw_file": "sample.wiff",
                "raw_scan_file": "sample.wiff.scan",
                "analysis_dir": "analysis",
                "run_mode": "final_pipeline",
            },
            "artifacts": {
                "lcmsms_agent_state": "state.json",
                "strict_entry_gate_manifest": "gate.json",
                "analysis_route": "route.json",
                "conversion_manifest": "conversion.json",
            },
            "events": [{"step": "identity_assignment_pubchem", "status": "complete"}],
        }
        state = derive_planner_state(record)
        self.assertEqual(state.current_stage, "environment_preflight")
        self.assertNotIn("identity_evidence", state.completed_stages)

    def test_peak_and_reference_script_order_is_fixed(self) -> None:
        linkage_scripts = STAGE_BY_KEY["feature_ms2_linkage"].scripts
        self.assertLess(
            linkage_scripts.index("link_feature_table_to_mgf.py"),
            linkage_scripts.index("build_peak_first_candidate_universe.py"),
        )
        identity_scripts = STAGE_BY_KEY["identity_evidence"].scripts
        self.assertEqual(
            identity_scripts,
            (
                "match_public_mgf_library.py",
                "build_candidate_identity_assignment.py",
                "build_pubchem_local_cache.py",
                "search_candidate_literature.py",
                "match_feature_literature_ms_evidence.py",
                "build_substance_reference_evidence.py",
                "build_identity_evidence_overview.py",
            ),
        )

    def test_paused_feature_checkpoint_blocks_downstream_agent_actions(self) -> None:
        state = derive_planner_state(
            {
                "run_id": "paused-feature-review",
                "status": "paused_review",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": "sample.wiff",
                    "raw_scan_file": "sample.wiff.scan",
                    "analysis_dir": "analysis",
                    "run_mode": "final_pipeline",
                },
                "artifacts": {
                    "feature_detection_checkpoint_feature_table": "features.csv",
                    "feature_detection_checkpoint_overview": "overview.png",
                },
            }
        )
        self.assertEqual(state.current_stage, "feature_detection")
        self.assertEqual(state.allowed_actions, ())
        self.assertIn("user_checkpoint_review_required:feature_detection", state.evidence_gaps)

    def test_paused_downstream_checkpoints_expose_no_agent_actions(self) -> None:
        base = {
            "run_id": "paused-downstream-review",
            "status": "paused_review",
            "request": {
                "plant": "citron", "plant_part": "peel", "flower_state": "nonflower",
                "polarity": "NEG", "raw_file": "sample.wiff", "raw_scan_file": "sample.wiff.scan",
                "analysis_dir": "analysis", "run_mode": "final_pipeline",
            },
        }
        for checkpoint in ("feature_ms2_linkage", "identity_evidence"):
            record = dict(base)
            record["artifacts"] = {"active_review_checkpoint": checkpoint}
            state = derive_planner_state(record)
            self.assertEqual(state.current_stage, checkpoint)
            self.assertEqual(state.allowed_actions, ())
            self.assertIn(f"user_checkpoint_review_required:{checkpoint}", state.evidence_gaps)


if __name__ == "__main__":
    unittest.main()
