#!/usr/bin/env python
"""Keep every MS2-linked chromatographic feature before identity annotation."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key is not None and str(row.get(key, "")).strip():
            return str(row[key]).strip()
    return ""


def to_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_mz_list(value: str) -> list[float]:
    values: list[float] = []
    for token in re.split(r"[;,|\s]+", value or ""):
        if not token:
            continue
        if ":" in token:
            token = token.split(":", 1)[0]
        number = to_float(token)
        if number is not None:
            values.append(number)
    return values


def load_targets(path: Path | None) -> list[tuple[str, float, list[float]]]:
    if path is None:
        return []
    targets: list[tuple[str, float, list[float]]] = []
    for row in read_csv(path):
        name = first(row, ["compound", "compound_or_family", "name", "target_name", "reference_name"])
        mz = to_float(first(row, ["target_mz", "target_precursor_mz", "precursor_mz", "expected_mz", "mz"]))
        fragments = parse_mz_list(first(row, ["target_diagnostic_fragments", "diagnostic_fragments", "diagnostic_ms2", "expected_fragments"]))
        if name and mz is not None:
            targets.append((name, mz, fragments))
    return targets


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a peak-first candidate universe without rule-based deletion.")
    parser.add_argument("--feature-ms2-link-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.06)
    parser.add_argument("--min-ms2-peaks", type=int, default=3)
    parser.add_argument("--polarity", choices=["POS", "NEG"], required=True)
    args = parser.parse_args()

    targets = load_targets(args.targets)
    input_rows = read_csv(args.feature_ms2_link_audit)
    candidates: list[dict[str, str]] = []
    target_rows = 0
    target_fragment_rows = 0
    for row in input_rows:
        status = first(row, ["mgf_link_status"])
        fragment_count = int(to_float(first(row, ["linked_mgf_fragment_count", "num_ms2_peaks"])) or 0)
        if status == "no_ms2_link" or fragment_count < args.min_ms2_peaks:
            continue
        precursor = to_float(first(row, ["precursor_mz", "feature_mz", "mz"]))
        fragments = parse_mz_list(first(row, ["top_ms2_fragments"]))
        annotations: list[str] = []
        evidence: list[str] = ["chromatographic_feature_detected", f"feature_ms2_link:{status}"]
        target_hit_count = 0
        expected_fragment_hit_count = 0
        if precursor is not None:
            for name, target_mz, expected in targets:
                error_ppm = (precursor - target_mz) / target_mz * 1_000_000.0
                if abs(error_ppm) > args.ppm:
                    continue
                target_hit_count += 1
                annotations.append(name)
                evidence.append(f"target_mz_10ppm:{name}:{error_ppm:.2f}ppm")
                hits = [target for target in expected if any(abs(target - fragment) <= args.fragment_tolerance_da for fragment in fragments)]
                if hits:
                    expected_fragment_hit_count += len(hits)
                    evidence.append("expected_fragment:" + ",".join(f"{value:.4f}" for value in hits[:5]))
        if target_hit_count:
            target_rows += 1
        if expected_fragment_hit_count:
            target_fragment_rows += 1
        out = dict(row)
        annotation = "; ".join(dict.fromkeys(annotations)) or "unknown MS2-linked chromatographic feature"
        out.update(
            {
                "initial_annotation": annotation,
                "candidate_annotations": annotation,
                "num_ms2_peaks": str(fragment_count),
                "target_mz_hit_count": str(target_hit_count),
                "expected_fragment_hit_count": str(expected_fragment_hit_count),
                "screening_evidence": "; ".join(dict.fromkeys(evidence)),
                "screening_source": "peak_first_openms_feature_then_ms2_link_no_rule_deletion",
                "ion_mode": "Positive" if args.polarity == "POS" else "Negative",
                "adduct": "[M+H]+" if args.polarity == "POS" else "[M-H]-",
            }
        )
        candidates.append(out)

    candidates.sort(key=lambda row: (to_float(first(row, ["rt_min", "feature_rt"])) or 0.0, to_float(first(row, ["precursor_mz", "feature_mz"])) or 0.0))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    candidates_path = args.out_dir / "feature_first_fresh_initial_screening_candidates.csv"
    write_csv(candidates_path, candidates)
    count_rows = [
        {"metric": "input_chromatographic_feature_rows", "count": len(input_rows), "meaning": "OpenMS or accepted feature-table rows before MS2 linking"},
        {"metric": "features_with_linked_ms2", "count": len(candidates), "meaning": "all chromatographic features with usable linked MS2; identity rules did not delete rows"},
        {"metric": "fresh_initial_screening_rows", "count": len(candidates), "meaning": "peak-first high-recall candidate universe"},
        {"metric": "target_mz_rows", "count": target_rows, "meaning": "linked features matching an active target precursor"},
        {"metric": "target_mz_plus_expected_fragment_rows", "count": target_fragment_rows, "meaning": "target precursor plus expected MS2 support"},
        {"metric": "unknown_ms2_linked_rows", "count": sum(not first(row, ["target_mz_hit_count"]) or first(row, ["target_mz_hit_count"]) == "0" for row in candidates), "meaning": "real MS2-linked peaks retained without a known target name"},
    ]
    write_csv(args.out_dir / "feature_first_fresh_initial_screening_count_summary.csv", [{key: str(value) for key, value in row.items()} for row in count_rows])
    summary = {
        "tool": "build_peak_first_candidate_universe.py",
        "status": "complete_peak_first_candidate_universe" if candidates else "blocked_missing_linked_ms2_features",
        "old_candidate_table_used_as_input": False,
        "rule_based_candidate_deletion": False,
        "processing_order": ["chromatographic_feature_detection", "feature_to_ms2_linking", "identity_annotation"],
        "inputs": {"feature_ms2_link_audit": str(args.feature_ms2_link_audit), "targets": str(args.targets) if args.targets else ""},
        "counts": {row["metric"]: row["count"] for row in count_rows},
        "outputs": {"candidates_csv": str(candidates_path)},
        "parameters": {"ppm": args.ppm, "fragment_tolerance_da": args.fragment_tolerance_da, "min_ms2_peaks": args.min_ms2_peaks, "polarity": args.polarity},
    }
    (args.out_dir / "feature_first_fresh_initial_screening_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0 if candidates else 2


if __name__ == "__main__":
    raise SystemExit(main())
