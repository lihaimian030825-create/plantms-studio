from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .ai_agent import ACTION_RUN_MODES


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_feedback(path: Path) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        decision_id = str(row.get("decision_id") or "")
        if decision_id:
            rows[decision_id] = row
    return rows


def export_training_examples(run_root: Path, feedback_path: Path, output_path: Path) -> dict[str, int]:
    feedback = _read_feedback(feedback_path)
    exported = 0
    rejected_without_correction = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for decision_path in sorted(run_root.glob("*/planner_decisions/*.json")):
            decision = _read_json(decision_path)
            decision_id = str(decision.get("decision_id") or "")
            review = feedback.get(decision_id)
            if not decision_id or not review:
                continue
            outcome = str(review.get("outcome") or "")
            correction = str(review.get("correction_action") or "")
            correct_action = decision.get("recommended_action") if outcome == "accepted" else correction
            if outcome == "rejected" and not correction:
                rejected_without_correction += 1
            allowed = [str(value) for value in decision.get("allowed_actions_at_decision") or []]
            row = {
                "schema_version": 1,
                "decision_id": decision_id,
                "input_state": {
                    "run_status": decision.get("run_status"),
                    "current_stage": decision.get("current_stage"),
                    "completed_stages": decision.get("completed_stages") or [],
                    "evidence_gaps": decision.get("evidence_gaps") or [],
                    "blockers": decision.get("blockers") or [],
                    "allowed_actions": allowed,
                    "target_scripts": decision.get("target_scripts") or [],
                    "expected_artifacts": decision.get("expected_artifacts") or [],
                    "stop_conditions": decision.get("stop_conditions") or [],
                },
                "proposed_action": decision.get("recommended_action"),
                "planned_step": decision.get("planned_step"),
                "expert_outcome": outcome,
                "correct_action": correct_action or None,
                "forbidden_actions": sorted(set(ACTION_RUN_MODES) - set(allowed)),
                "failure_reason": review.get("note") or "",
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            exported += 1
    return {"exported_examples": exported, "rejected_without_correction": rejected_without_correction}


def main() -> int:
    parser = argparse.ArgumentParser(description="Export reviewed PlantMS Planner trajectories as JSONL.")
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--feedback", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    summary = export_training_examples(args.run_root, args.feedback, args.out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
