#!/usr/bin/env python3
"""Verify benchmark-to-policy consistency and separate identity accuracy layers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected_json_object:{path}")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-benchmark", required=True, type=Path)
    parser.add_argument("--release-policy", required=True, type=Path)
    parser.add_argument("--manual-target-benchmark", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    benchmark = read_json(args.public_benchmark)
    policy = read_json(args.release_policy)
    blind = (benchmark.get("results") or {}).get("blind") or {}
    release_gate = policy.get("release_gate") or {}
    observed = {
        "precision": float(blind.get("precision", 0.0) or 0.0),
        "recall": float(blind.get("recall", 0.0) or 0.0),
        "unknown_rejection_rate": float(blind.get("unknown_rejection_rate", 0.0) or 0.0),
    }
    required = {
        "precision": float(release_gate.get("minimum_precision", 0.0) or 0.0),
        "recall": float(release_gate.get("minimum_recall", 0.0) or 0.0),
    }
    benchmark_passes = observed["precision"] >= required["precision"] and observed["recall"] >= required["recall"]
    policy_enables = bool(policy.get("thresholds_frozen")) and bool(policy.get("exact_name_promotion_enabled"))
    metric_consistent = (
        abs(observed["precision"] - float(release_gate.get("observed_blind_precision", -1))) < 1e-12
        and abs(observed["recall"] - float(release_gate.get("observed_blind_recall", -1))) < 1e-12
        and abs(observed["unknown_rejection_rate"] - float(release_gate.get("observed_unknown_rejection_rate", -1))) < 1e-12
    )
    policy_consistent = metric_consistent and policy_enables == benchmark_passes

    manual_layer: dict[str, Any]
    if args.manual_target_benchmark and args.manual_target_benchmark.exists():
        manual_layer = {"status": "available", "artifact": str(args.manual_target_benchmark), "summary": read_json(args.manual_target_benchmark)}
    else:
        manual_layer = {
            "status": "not_available_current_artifact",
            "hard_statement": "No current 29-target benchmark artifact was supplied; peak/RT/MS1-MS2 coverage is not inferred from historical chat or deleted runs.",
        }

    report = {
        "status": "complete_accuracy_audit" if policy_consistent else "blocked_identity_release_policy_mismatch",
        "public_spectral_identity_layer": {
            "benchmark_status": benchmark.get("status", ""),
            "source_spectra": benchmark.get("source_spectra", 0),
            "repeated_compound_mode_adduct_groups": benchmark.get("repeated_compound_mode_adduct_groups", 0),
            "blind": observed,
            "required": required,
            "release_gate_passed": benchmark_passes,
            "exact_name_promotion_enabled": policy_enables,
        },
        "manual_29_target_peak_rt_ms1_ms2_layer": manual_layer,
        "level1_identity_layer": {
            "status": "not_validated",
            "confirmed_level1_claim_allowed": False,
            "hard_statement": "This public-spectrum benchmark does not validate same-method standards, raw conversion, chromatographic peaks, RT linkage, blanks, or QC.",
        },
        "policy_consistent_with_benchmark": policy_consistent,
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "identity_release_accuracy_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if policy_consistent else 2


if __name__ == "__main__":
    raise SystemExit(main())
