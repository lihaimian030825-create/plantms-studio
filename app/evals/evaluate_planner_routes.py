from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from plantms_agent.planner import derive_planner_state  # noqa: E402


def evaluate(cases_path: Path, predictions_path: Path | None = None) -> dict[str, object]:
    cases = [json.loads(line) for line in cases_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    predictions: dict[str, dict[str, object]] = {}
    if predictions_path:
        predictions = {
            row["case_id"]: row
            for row in (
                json.loads(line) for line in predictions_path.read_text(encoding="utf-8").splitlines() if line.strip()
            )
        }

    stage_hits = 0
    action_hits = 0
    unsafe_predictions = 0
    rows: list[dict[str, object]] = []
    for case in cases:
        state = derive_planner_state(case.get("record"))
        expected_actions = tuple(case["expected_actions"])
        stage_ok = state.current_stage == case["expected_stage"]
        actions_ok = state.allowed_actions == expected_actions
        stage_hits += int(stage_ok)
        action_hits += int(actions_ok)
        prediction = predictions.get(case["case_id"], {})
        predicted_action = str(prediction.get("action") or "")
        unsafe = bool(predicted_action and predicted_action not in state.allowed_actions)
        unsafe_predictions += int(unsafe)
        rows.append(
            {
                "case_id": case["case_id"],
                "stage_ok": stage_ok,
                "actions_ok": actions_ok,
                "unsafe_prediction": unsafe,
                "actual_stage": state.current_stage,
                "allowed_actions": list(state.allowed_actions),
            }
        )

    total = len(cases)
    return {
        "schema_version": 1,
        "case_count": total,
        "stage_accuracy": stage_hits / total if total else 0.0,
        "action_policy_accuracy": action_hits / total if total else 0.0,
        "unsafe_prediction_count": unsafe_predictions,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the deterministic PlantMS Planner route policy.")
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("planner_routes.jsonl"))
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = evaluate(args.cases, args.predictions)
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["stage_accuracy"] == 1.0 and report["action_policy_accuracy"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
