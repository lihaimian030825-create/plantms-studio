#!/usr/bin/env python
"""Find candidates that are not already covered by manual/reference targets."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from annotation_name_utils import family_key, normalize_name  # noqa: E402


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], columns: list[str]) -> str:
    for column in columns:
        value = row.get(column)
        if value not in (None, ""):
            return str(value).strip()
    lower = {key.lower().strip(): key for key in row}
    for column in columns:
        key = lower.get(column.lower())
        if key and row.get(key) not in (None, ""):
            return str(row[key]).strip()
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value in (None, ""):
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", str(value))
        return float(match.group(0)) if match else None
    except ValueError:
        return None


def ppm(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def main() -> int:
    parser = argparse.ArgumentParser(description="List evidence candidates beyond a manual/reference target list.")
    parser.add_argument("--manual-targets", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mz-ppm", type=float, default=10.0)
    args = parser.parse_args()

    manual = read_csv(args.manual_targets)
    candidates = read_csv(args.candidates)
    manual_mz = [to_float(first(row, ["target_mz", "manual_mz", "precursor_mz", "MS (m/z)"])) for row in manual]
    manual_mz = [mz for mz in manual_mz if mz is not None]
    manual_names = {normalize_name(first(row, ["compound", "manual_name", "reference_name", "name"])) for row in manual}
    manual_families = {family_key(first(row, ["compound", "manual_name", "reference_name", "name"])) for row in manual}

    out_rows: list[dict[str, str]] = []
    for row in candidates:
        name = first(
            row,
            [
                "Tentative identification",
                "annotation",
                "candidate_name",
                "existing_annotation",
                "library_compound",
                "refined_tentative_identification",
            ],
        )
        mz = to_float(first(row, ["MS (m/z) [M-H]-", "MS (m/z)", "precursor_mz", "feature_mz", "mz"]))
        name_hit = normalize_name(name) in manual_names or family_key(name) in manual_families
        mz_hit = mz is not None and any(abs(ppm(mz, target)) <= args.mz_ppm for target in manual_mz if target)
        if name_hit or mz_hit:
            continue
        out_rows.append(
            {
                "feature_id": first(row, ["Feature ID", "feature_id", "peak_id", "Peak"]),
                "rt_min": first(row, ["RT (min)", "rt_min", "rt"]),
                "mz": f"{mz:.6f}" if mz is not None else "",
                "candidate_name": name,
                "class": first(row, ["Class", "class", "existing_class"]),
                "evidence_status": first(row, ["Latest skill evidence status", "Evidence status", "evidence_status"]),
                "evidence_chain": first(row, ["Latest evidence chain", "Reference / evidence", "evidence_chain"]),
                "manual_relation": f"not_in_manual_by_name_family_or_{args.mz_ppm:g}ppm_mz",
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    fields = ["feature_id", "rt_min", "mz", "candidate_name", "class", "evidence_status", "evidence_chain", "manual_relation"]
    with (args.out_dir / "beyond_manual_candidates.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(out_rows)

    summary = {
        "manual_targets": len(manual),
        "candidate_rows": len(candidates),
        "beyond_manual_rows": len(out_rows),
        "mz_ppm": args.mz_ppm,
        "evidence_status_counts": dict(Counter(row["evidence_status"] for row in out_rows)),
    }
    (args.out_dir / "beyond_manual_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
