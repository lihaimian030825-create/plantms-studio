#!/usr/bin/env python
"""Score MGF fallback features for qualitative-reporting reliability."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path


FRAG_SPLIT = re.compile(r"[;,]\s*")


def to_float(value: str | None, default: float | None = None) -> float | None:
    try:
        if value in (None, ""):
            return default
        return float(str(value).strip())
    except Exception:
        return default


def to_int(value: str | None, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except Exception:
        return default


def count_fragments(text: str | None) -> int:
    if not text:
        return 0
    return sum(1 for item in FRAG_SPLIT.split(text) if ":" in item)


def score_row(row: dict[str, str]) -> dict[str, str]:
    spectra = to_int(row.get("spectra_in_feature"), 0)
    rt = to_float(row.get("rt_min"), 0.0) or 0.0
    rt_start = to_float(row.get("rt_start_min"), rt) or rt
    rt_end = to_float(row.get("rt_end_min"), rt) or rt
    precursor = to_float(row.get("precursor_mz"), 0.0) or 0.0
    fragments = count_fragments(row.get("top_ms2_fragments"))
    rt_width = max(0.0, rt_end - rt_start)

    flags: list[str] = []
    points = 0

    if spectra >= 3:
        points += 3
    elif spectra == 2:
        points += 2
    elif spectra == 1:
        points += 1
        flags.append("single_ms2_spectrum")
    else:
        flags.append("no_ms2_spectrum_count")

    if fragments >= 6:
        points += 3
    elif fragments >= 4:
        points += 2
    elif fragments >= 2:
        points += 1
        flags.append("few_ms2_fragments")
    else:
        flags.append("too_few_ms2_fragments")

    if 0.3 <= rt <= 55:
        points += 1
    else:
        flags.append("rt_outside_usual_lc_window")

    if rt_width > 0:
        points += 1
    else:
        flags.append("single_scan_or_unresolved_rt_width")

    if precursor < 80 or precursor > 1500:
        flags.append("precursor_mz_outside_common_small_molecule_range")

    if spectra >= 2 and fragments >= 4 and not any(
        flag in flags
        for flag in (
            "too_few_ms2_fragments",
            "precursor_mz_outside_common_small_molecule_range",
            "rt_outside_usual_lc_window",
        )
    ):
        quality = "A_high_mgf_confidence"
    elif points >= 5 and fragments >= 4:
        quality = "B_usable_with_support"
    elif fragments >= 2:
        quality = "C_review_only"
    else:
        quality = "D_do_not_report_from_mgf_alone"

    out = dict(row)
    out.update(
        {
            "mgf_quality": quality,
            "mgf_quality_points": str(points),
            "fragment_count": str(fragments),
            "rt_width_min": f"{rt_width:.4f}",
            "mgf_quality_flags": "; ".join(flags),
        }
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Score MGF fallback feature quality.")
    parser.add_argument("--features", required=True, help="mgf_all_features.csv from discover_from_mgf.py")
    parser.add_argument("--out", required=True, help="Output scored CSV")
    parser.add_argument("--summary", help="Optional summary JSON path")
    args = parser.parse_args()

    features = Path(args.features)
    out = Path(args.out)
    rows: list[dict[str, str]]
    with features.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = csv.DictReader(handle)
        rows = [score_row(row) for row in reader]
        fieldnames = list(reader.fieldnames or [])

    extra = ["mgf_quality", "mgf_quality_points", "fragment_count", "rt_width_min", "mgf_quality_flags"]
    fieldnames = fieldnames + [field for field in extra if field not in fieldnames]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    counts = Counter(row["mgf_quality"] for row in rows)
    summary = {"input": str(features), "output": str(out), "total_features": len(rows), "quality_counts": dict(counts)}
    if args.summary:
        Path(args.summary).write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    else:
        print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
