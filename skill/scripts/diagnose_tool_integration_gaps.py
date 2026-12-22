#!/usr/bin/env python
"""Diagnose why installed LC-MS/MS tools did or did not become evidence."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def exists(path: Path | None) -> bool:
    return bool(path and path.exists())


def find_files(root: Path, patterns: list[str], max_hits: int = 50) -> list[str]:
    if not root.exists():
        return []
    hits: list[str] = []
    for pattern in patterns:
        for path in root.rglob(pattern):
            if path.is_file():
                hits.append(str(path))
                if len(hits) >= max_hits:
                    return sorted(set(hits))
    return sorted(set(hits))


def read_text_guess_encoding(path: Path) -> str:
    data = path.read_bytes()
    if not data:
        return ""
    sample = data[:4096]
    if sample.count(b"\x00") > max(10, len(sample) // 10):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return data.decode(encoding, errors="replace")
            except Exception:
                pass
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding, errors="replace")
        except Exception:
            pass
    return data.decode("utf-8", errors="replace")


def csv_row_count(path: Path | None) -> int:
    if not path or not path.exists():
        return 0
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            reader = csv.reader(handle)
            next(reader, None)
            return sum(1 for _ in reader)
    except Exception:
        return 0


def mzmine_official_batch_complete(project_dir: Path) -> tuple[bool, list[str]]:
    tables = [
        path
        for path in find_files(project_dir, ["*mzmine*full_feature_table.csv", "*mzmine*feature_table.csv"], max_hits=50)
        if "mzmine4_official_batch" in path.lower() and csv_row_count(Path(path)) > 0
    ]
    logs = find_files(project_dir, ["*mzmine*official*batch*.log", "*mzmine4*official*.log"], max_hits=20)
    complete_logs: list[str] = []
    for log_path in logs:
        try:
            normalized = " ".join(read_text_guess_encoding(Path(log_path)).split())
        except Exception:
            continue
        has_required = all(
            marker in normalized
            for marker in ["Finished a batch of", "Export to CSV file", "status FINISHED"]
        )
        has_resolver = "Local minimum feature resolver" in normalized or "Feature recognition" in normalized
        has_ms2_pairing = "MS/MS scan pairing: true" in normalized or "GroupedMs2RefinementProcessor" in normalized
        if has_required and has_resolver and has_ms2_pairing:
            complete_logs.append(log_path)
    return bool(tables and complete_logs), tables + complete_logs


def first_existing(paths: list[str]) -> Path | None:
    for path in paths:
        candidate = Path(path)
        if candidate.exists():
            return candidate
    return None


def read_csv_rows(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def count_by(rows: list[dict[str, str]], column: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = row.get(column, "") or ""
        counts[value] = counts.get(value, 0) + 1
    return counts


def best_eic_audit(project_dir: Path) -> Path | None:
    candidates = [Path(path) for path in find_files(project_dir, ["eic_peak_image_audit.csv"], max_hits=100)]
    if not candidates:
        return None
    scored: list[tuple[int, int, float, Path]] = []
    for path in candidates:
        rows = read_csv_rows(path)
        hardened_bonus = 1 if "hardened" in str(path).lower() or "full" in str(path).lower() else 0
        scored.append((len(rows), hardened_bonus, path.stat().st_mtime, path))
    scored.sort(reverse=True)
    return scored[0][3]


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose missing artifacts that block installed MS tools from evidence use.")
    parser.add_argument("--project-dir", required=True, type=Path)
    parser.add_argument("--tools-dir", default=Path("tools"), type=Path)
    parser.add_argument("--feature-table", action="append", default=[], type=Path)
    parser.add_argument("--eic-audit", type=Path)
    parser.add_argument("--sirius-summary-dir", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    msdial_methods = find_files(
        args.project_dir,
        ["*.method", "*.mtd", "*.lbm", "*msdial*param*.txt", "*MSDIAL*param*.txt", "method_*_minimal.txt"],
    )
    msdial_outputs = find_files(args.project_dir, ["*.mzTab", "*.mdpeak", "*.mdmsp", "*.mdalign"])
    mzmine_batches = find_files(args.project_dir, ["*.mzbatch", "*mzmine*batch*.xml", "*batch*.xml"])
    mzmine_official_complete, mzmine_official_found = mzmine_official_batch_complete(args.project_dir)
    mzmine_internal_exports = find_files(
        args.project_dir,
        ["*mzmine*chrombuilder*features*internal*.csv", "mzmine_internal_feature_export_manifest.json"],
    )
    mzmine_batch_attempts = find_files(
        args.project_dir,
        ["*mzmine*official*attempt*.json", "*mzmine*batch*attempt*.json", "*mzmine*login*blocked*.json"],
    )
    spec2vec_models = find_files(args.project_dir, ["*spec2vec*.model", "*word2vec*.model"])
    ms2deep_models = find_files(args.project_dir, ["*ms2deep*.hdf5", "*ms2deep*.keras", "*ms2deep*.pt", "*ms2deep*.pkl"])
    if args.tools_dir.exists():
        spec2vec_models += find_files(args.tools_dir, ["*spec2vec*.model", "*word2vec*.model"], max_hits=20)
        ms2deep_models += find_files(args.tools_dir, ["*ms2deep*.hdf5", "*ms2deep*.keras", "*ms2deep*.pt", "*ms2deep*.pkl"], max_hits=20)
    ml_scores = find_files(args.project_dir, ["ml_similarity_edges.csv", "ml_similarity_preflight.json"])
    feature_tables = [str(path) for path in args.feature_table if path.exists()]
    if not feature_tables:
        feature_tables = find_files(
            args.project_dir,
            [
                "*msdial_features_standard.csv",
                "step4_msdial_row_level_features.csv",
                "*feature_mgf_ms2_link_audit.csv",
                "*mzmine*chrombuilder*features*internal*.csv",
                "*mzmine*full_feature_table.csv",
            ],
            max_hits=20,
        )

    eic_audit = args.eic_audit or best_eic_audit(args.project_dir)
    eic_rows = read_csv_rows(eic_audit)
    sirius_summary_files = []
    if args.sirius_summary_dir and args.sirius_summary_dir.exists():
        sirius_summary_files = [
            str(args.sirius_summary_dir / name)
            for name in [
                "formula_identifications.csv",
                "structure_identifications.csv",
                "canopus_formula_summary.csv",
                "canopus_structure_summary.csv",
            ]
            if (args.sirius_summary_dir / name).exists()
        ]

    gaps: list[dict[str, Any]] = []
    def add(tool: str, status: str, reason: str, needed: list[str], found: list[str] | None = None) -> None:
        gaps.append({"tool": tool, "status": status, "reason": reason, "needed": needed, "found": found or []})

    add(
        "MS-DIAL",
        "used_feature_outputs_available" if msdial_outputs and feature_tables else ("ready_to_run" if msdial_methods else "blocked_missing_method"),
        "MS-DIAL requires a validated LC-MS method/parameter file and exported feature table before it can be evidence.",
        ["validated MS-DIAL LC-MS method file", "exported aligned feature table"],
        msdial_methods + msdial_outputs,
    )
    add(
        "MZmine",
        (
            "complete_official_batch_export"
            if mzmine_official_complete
            else "usable_partial_internal_feature_export"
            if mzmine_internal_exports
            else ("ready_to_run" if mzmine_batches else "blocked_missing_batch_xml")
        ),
        (
            "MZmine official batch produced a non-empty full feature table and completion log with resolver, MS2 pairing/refinement, and CSV export markers."
            if mzmine_official_complete
            else "MZmine internal chromatogram-builder export can support feature-detection cross-checks, but it does not replace resolver/deconvolution, official export, isotope/adduct grouping, or strict MS2-paired MZmine evidence."
            if mzmine_internal_exports
            else "MZmine batch mode requires a validated batch XML/mzbatch and exported feature list."
        ),
        [
            "validated MZmine batch XML or mzbatch",
            "exported feature list",
            "resolver/MS2-pairing output for complete MZmine evidence",
        ],
        mzmine_official_found + mzmine_internal_exports + mzmine_batches + mzmine_batch_attempts,
    )
    add(
        "Feature table route",
        "available" if feature_tables else "blocked_missing_feature_table",
        "MGF spectra alone do not prove chromatographic feature boundaries, feature-MS2 linkage, blank filtering, or QC stability.",
        ["vendor/MS-DIAL/MZmine/OpenMS feature table", "feature-to-MGF link audit", "peak evidence audit"],
        feature_tables,
    )
    add(
        "Spec2Vec",
        "scores_written_or_ready" if spec2vec_models and ml_scores else ("ready_to_score" if spec2vec_models else "blocked_missing_trained_model"),
        "The package can be installed but scores require a trained Word2Vec/Spec2Vec model.",
        ["trained Spec2Vec/Word2Vec model file"],
        spec2vec_models + ml_scores,
    )
    add(
        "MS2DeepScore",
        "scores_written_or_ready" if ms2deep_models and ml_scores else ("ready_to_score" if ms2deep_models else "blocked_missing_trained_model"),
        "The package can be installed but scores require a trained MS2DeepScore model file.",
        ["trained MS2DeepScore model file"],
        ms2deep_models + ml_scores,
    )
    add(
        "SIRIUS summary",
        "available" if sirius_summary_files else "blocked_no_summary_csv",
        "SIRIUS counts as evidence only after formula/structure/CANOPUS summary CSV files are written and parsed.",
        ["formula_identifications.csv or CANOPUS/structure summary CSV"],
        sirius_summary_files,
    )

    eic_summary = {
        "audit_file": str(eic_audit) if eic_audit else "",
        "rows": len(eic_rows),
        "image_status_counts": count_by(eic_rows, "eic_image_status"),
        "eic_status_counts": count_by(eic_rows, "eic_status"),
        "local_peak_status_counts": count_by(eic_rows, "local_peak_status"),
        "note": "image_written means a plot was generated; eic_extracted means strict global-window pass; local_peak_pass means target-RT local signal is present but may still need coelution/blank/manual review.",
    }

    report = {
        "project_dir": str(args.project_dir),
        "tools_dir": str(args.tools_dir),
        "gaps": gaps,
        "eic_summary": eic_summary,
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "tool_integration_gap_report.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    with (args.out_dir / "tool_integration_gap_report.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        fields = ["tool", "status", "reason", "needed", "found"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in gaps:
            writer.writerow(
                {
                    "tool": row["tool"],
                    "status": row["status"],
                    "reason": row["reason"],
                    "needed": "; ".join(row["needed"]),
                    "found": "; ".join(row["found"]),
                }
            )
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
