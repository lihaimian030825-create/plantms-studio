#!/usr/bin/env python3
"""Stateful intake and entry controller for plant LC-MS/MS analysis."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parents[1]
ENTRY_GATE = SKILL_DIR / "scripts" / "strict_entry_gate.py"

PLANT_ALIASES = {
    "\u9999\u6a7c": "citron",
    "\u67b8\u6a7c": "citron",
    "\u9999\u6ade": "citron",
    "\u67d1\u6a58": "citrus",
    "\u6c99\u68d8": "seabuckthorn",
    "\u84dd\u975b\u679c": "bluehoneysuckle",
    "\u59d1\u5a18\u679c": "physalis",
    "\u6851\u845a": "mulberry",
    "\u5609\u5b9d\u679c": "jaboticaba",
    "\u8513\u8d8a\u8393": "cranberry",
}
PART_ALIASES = {
    "\u679c\u5b9e": "fruit",
    "\u679c\u5b50": "fruit",
    "\u679c\u8089": "pulp",
    "\u679c\u76ae": "peel",
    "\u8868\u76ae": "peel",
    "\u76ae": "peel",
    "\u5916\u76ae": "peel",
    "\u67d1\u6a58\u76ae": "peel",
    "\u67d1\u6a58\u7c7b\u7684\u76ae": "peel",
    "\u9999\u6a7c\u76ae": "peel",
    "\u6a58\u76ae": "peel",
    "\u53f6": "leaf",
    "\u53f6\u7247": "leaf",
    "\u6839": "root",
    "\u830e": "stem",
    "\u679d": "branch",
    "\u79cd\u5b50": "seed",
    "\u82b1": "flower",
    "\u82b1\u74e3": "petal",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def canonical_token(value: str, aliases: dict[str, str]) -> str:
    mapped = aliases.get(value.strip(), value.strip().lower())
    token = re.sub(r"[^a-z0-9]+", "_", mapped).strip("_")
    return token


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect mandatory sample identity and run the non-bypassable LC-MS/MS entry gate."
    )
    parser.add_argument("--raw-file", required=True, type=Path)
    parser.add_argument("--raw-scan-file", type=Path)
    parser.add_argument("--plant", help="Plant/species or stable plant code.")
    parser.add_argument("--plant-part", help="Plant part, for example peel, fruit, leaf, root, seed, or flower.")
    parser.add_argument(
        "--flower-state",
        choices=["flower", "nonflower", "unknown"],
        help="Legacy transport field: flower=anthocyanin present, nonflower=anthocyanin absent.",
    )
    parser.add_argument("--polarity", choices=["POS", "NEG"])
    parser.add_argument("--analysis-profile", choices=["full_evidence", "group_ms_match"], default="full_evidence")
    parser.add_argument("--sample-id", default="001")
    parser.add_argument("--metadata", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    out_dir = args.out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    required = {
        "plant": args.plant,
        "plant_part": args.plant_part,
        "flower_state": args.flower_state,
        "polarity": args.polarity,
    }
    missing = [key for key, value in required.items() if not value]
    if args.flower_state == "unknown" and args.analysis_profile != "group_ms_match":
        missing.append("anthocyanin_state_required_for_full_evidence")
    state_path = out_dir / "lcmsms_agent_state.json"
    if missing:
        state = {
            "agent": "plant_lcmsms_execution_agent",
            "generated_at_utc": utc_now(),
            "status": "blocked_missing_sample_metadata",
            "continue_allowed": False,
            "missing_fields": missing,
            "raw_processing_started": False,
            "next_action": "request_only_missing_sample_metadata",
        }
        write_json(state_path, state)
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 2

    plant = canonical_token(args.plant or "", PLANT_ALIASES)
    part = canonical_token(args.plant_part or "", PART_ALIASES)
    if args.analysis_profile == "group_ms_match":
        plant = plant or "user_declared_plant"
        part = part or "user_declared_part"
    sample_id = canonical_token(args.sample_id, {}) or "001"
    if not plant or not part:
        missing_or_invalid = []
        if not plant:
            missing_or_invalid.append("plant_unmapped_to_stable_code")
        if not part:
            missing_or_invalid.append("plant_part_unmapped_to_supported_code")
        state = {
            "agent": "plant_lcmsms_execution_agent",
            "generated_at_utc": utc_now(),
            "status": "blocked_invalid_sample_metadata",
            "continue_allowed": False,
            "missing_fields": missing_or_invalid,
            "accepted_fix": "Provide an ASCII plant code such as citron, citrus_medica, mulberry, or add the Chinese alias to PLANT_ALIASES.",
            "raw_processing_started": False,
            "next_action": "request_corrected_sample_metadata",
        }
        write_json(state_path, state)
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 2

    sample_label = "_".join([plant, part, args.flower_state or "", args.polarity or "", sample_id])
    gate_dir = out_dir / "00_strict_entry_gate"
    command = [
        sys.executable,
        str(ENTRY_GATE),
        "--raw-file",
        str(args.raw_file),
        "--sample-label",
        sample_label,
        "--user-sample-description",
        f"{args.plant} {args.plant_part} {args.flower_state} {args.polarity}",
        "--out-dir",
        str(gate_dir),
    ]
    if args.raw_scan_file:
        command.extend(["--raw-scan-file", str(args.raw_scan_file)])
    if args.metadata:
        command.extend(["--metadata", str(args.metadata)])
    if args.analysis_profile == "group_ms_match":
        command.extend(["--screening-only", "--declared-polarity", args.polarity,
                        "--declared-anthocyanin", args.flower_state,
                        "--declared-plant", plant, "--declared-part", part])

    completed = subprocess.run(command, text=True, capture_output=True, check=False)
    gate_manifest_path = gate_dir / "strict_entry_gate_manifest.json"
    gate_manifest = {}
    if gate_manifest_path.exists():
        gate_manifest = json.loads(gate_manifest_path.read_text(encoding="utf-8"))
    passed = completed.returncode == 0 and gate_manifest.get("status") == "pass"
    state = {
        "agent": "plant_lcmsms_execution_agent",
        "generated_at_utc": utc_now(),
        "status": "entry_gate_passed_ready_for_conversion" if passed else gate_manifest.get("status", "blocked_entry_gate_failed"),
        "continue_allowed": passed,
        "raw_processing_started": False,
        "sample_metadata": {
            "plant_user_value": args.plant,
            "plant_code": plant,
            "plant_part_user_value": args.plant_part,
            "plant_part_code": part,
            "flower_state": args.flower_state,
            "anthocyanin_state": {"flower": "present", "nonflower": "absent"}.get(args.flower_state, "unknown"),
            "analysis_profile": args.analysis_profile,
            "polarity": args.polarity,
            "sample_id": args.sample_id,
            "structured_sample_label": sample_label,
        },
        "entry_gate_manifest": str(gate_manifest_path),
        "entry_gate_returncode": completed.returncode,
        "next_action": "run_raw_conversion_and_qa" if passed else "resolve_entry_gate_block",
    }
    write_json(state_path, state)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0 if passed else completed.returncode or 2


if __name__ == "__main__":
    raise SystemExit(main())
