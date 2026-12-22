#!/usr/bin/env python
"""Audit LC-MS feature tables with blank/QC/sample metadata."""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def to_float(value: str | None) -> float:
    try:
        if value is None or str(value).strip() == "":
            return 0.0
        value = str(value).replace(",", "").strip()
        return float(value)
    except Exception:
        return 0.0


def mean(values: list[float]) -> float:
    return statistics.mean(values) if values else 0.0


def cv(values: list[float]) -> float:
    positives = [value for value in values if value > 0]
    if len(positives) < 2:
        return math.inf
    avg = statistics.mean(positives)
    if avg <= 0:
        return math.inf
    return statistics.stdev(positives) / avg * 100.0


def missing_rate(values: list[float]) -> float:
    if not values:
        return 100.0
    return sum(1 for value in values if value <= 0) / len(values) * 100.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Filter a feature table with blank/QC/sample metadata.")
    parser.add_argument("--feature-table", required=True, help="CSV feature table with sample intensity columns.")
    parser.add_argument("--metadata", required=True, help="CSV with sample_id and sample_type columns.")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--sample-id-column", default="sample_id")
    parser.add_argument("--sample-type-column", default="sample_type")
    parser.add_argument("--blank-ratio-min", type=float, default=3.0, help="sample mean / blank mean threshold.")
    parser.add_argument("--qc-cv-max", type=float, default=30.0, help="Maximum QC CV percentage.")
    parser.add_argument("--sample-missing-max", type=float, default=50.0, help="Maximum sample missing percentage.")
    args = parser.parse_args()

    feature_rows = read_csv(Path(args.feature_table))
    metadata = read_csv(Path(args.metadata))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sample_cols = []
    blank_cols = []
    qc_cols = []
    for row in metadata:
        sid = row.get(args.sample_id_column, "")
        stype = row.get(args.sample_type_column, "").strip().lower()
        if not sid:
            continue
        if stype == "blank":
            blank_cols.append(sid)
        elif stype == "qc":
            qc_cols.append(sid)
        elif stype == "sample":
            sample_cols.append(sid)

    audited: list[dict[str, str]] = []
    for row in feature_rows:
        sample_values = [to_float(row.get(col)) for col in sample_cols if col in row]
        blank_values = [to_float(row.get(col)) for col in blank_cols if col in row]
        qc_values = [to_float(row.get(col)) for col in qc_cols if col in row]

        sample_mean = mean(sample_values)
        blank_mean = mean(blank_values)
        blank_ratio = sample_mean / blank_mean if blank_mean > 0 else math.inf
        qc_cv = cv(qc_values) if qc_values else math.inf
        sample_missing = missing_rate(sample_values)

        flags = []
        if blank_cols and blank_ratio < args.blank_ratio_min:
            flags.append("blank_high_or_background")
        if qc_cols and qc_cv > args.qc_cv_max:
            flags.append("qc_cv_high")
        if sample_missing > args.sample_missing_max:
            flags.append("sample_missing_high")
        if not sample_cols:
            flags.append("no_sample_columns_mapped")
        if not blank_cols:
            flags.append("no_blank_columns_mapped")
        if not qc_cols:
            flags.append("no_qc_columns_mapped")

        if any(flag in flags for flag in ("blank_high_or_background", "qc_cv_high", "sample_missing_high", "no_sample_columns_mapped")):
            qc_status = "review_or_filter"
        elif "no_blank_columns_mapped" in flags or "no_qc_columns_mapped" in flags:
            qc_status = "usable_but_incomplete_qc"
        else:
            qc_status = "pass_feature_qc"

        out = dict(row)
        out.update(
            {
                "sample_mean": f"{sample_mean:.6g}",
                "blank_mean": f"{blank_mean:.6g}",
                "sample_blank_ratio": "inf" if math.isinf(blank_ratio) else f"{blank_ratio:.3f}",
                "qc_cv_pct": "inf" if math.isinf(qc_cv) else f"{qc_cv:.2f}",
                "sample_missing_pct": f"{sample_missing:.2f}",
                "feature_qc_status": qc_status,
                "feature_qc_flags": "; ".join(flags),
            }
        )
        audited.append(out)

    fieldnames = list(feature_rows[0].keys()) if feature_rows else []
    extras = [
        "sample_mean",
        "blank_mean",
        "sample_blank_ratio",
        "qc_cv_pct",
        "sample_missing_pct",
        "feature_qc_status",
        "feature_qc_flags",
    ]
    fieldnames += [field for field in extras if field not in fieldnames]

    with (out_dir / "feature_table_qc_audit.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(audited)

    summary = {
        "feature_table": str(args.feature_table),
        "metadata": str(args.metadata),
        "features": len(audited),
        "sample_columns": sample_cols,
        "blank_columns": blank_cols,
        "qc_columns": qc_cols,
        "status_counts": {},
    }
    for row in audited:
        summary["status_counts"][row["feature_qc_status"]] = summary["status_counts"].get(row["feature_qc_status"], 0) + 1
    (out_dir / "feature_table_qc_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
