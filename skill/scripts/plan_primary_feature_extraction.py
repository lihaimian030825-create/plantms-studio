#!/usr/bin/env python
"""Plan and audit the primary LC-MS feature-extraction route.

This script does not invent MS-DIAL or MZmine parameters. It selects the
strongest defensible route from the evidence available now, records missing
items, and writes commands/requirements needed to make Step 4 reproducible.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_header(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as handle:
        reader = csv.reader(handle)
        return next(reader, [])


def find_paths(names: list[str], tools_dir: Path | None) -> list[str]:
    found: list[str] = []
    for name in names:
        path = shutil.which(name)
        if path:
            found.append(str(Path(path)))
    if tools_dir and tools_dir.exists():
        for name in names:
            found.extend(str(path) for path in tools_dir.rglob(name))
    seen: set[str] = set()
    unique: list[str] = []
    for path in found:
        key = path.lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def detect_columns(header: list[str]) -> dict[str, list[str]]:
    lower = {column.lower().strip(): column for column in header}

    def find_any(tokens: list[str]) -> list[str]:
        hits = []
        for low, original in lower.items():
            if any(token in low for token in tokens):
                hits.append(original)
        return hits

    return {
        "rt_columns": find_any(["rt", "retention"]),
        "mz_columns": find_any(["mz", "m/z", "mass"]),
        "area_columns": find_any(["area", "height", "intensity", "abundance"]),
        "ms2_columns": find_any(["ms2", "ms/ms", "fragment", "spectrum"]),
        "id_columns": find_any(["feature", "peak", "id", "alignment"]),
    }


def audit_feature_table(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(path),
        "exists": path.exists(),
        "status": "missing",
        "flags": [],
        "header": [],
        "column_hits": {},
    }
    if not path.exists():
        result["flags"].append("feature_table_file_missing")
        return result
    try:
        header = read_header(path)
    except Exception as exc:
        result["status"] = "parse_error"
        result["flags"].append(f"feature_table_parse_error:{exc}")
        return result

    result["header"] = header
    hits = detect_columns(header)
    result["column_hits"] = hits
    flags: list[str] = []
    if not hits["mz_columns"]:
        flags.append("missing_mz_column")
    if not hits["rt_columns"]:
        flags.append("missing_rt_column")
    if not hits["area_columns"]:
        flags.append("missing_area_or_intensity_columns")
    if not hits["id_columns"]:
        flags.append("missing_feature_id_column")
    if not hits["ms2_columns"]:
        flags.append("missing_ms2_link_columns")

    result["flags"] = flags
    if any(flag in flags for flag in ("missing_mz_column", "missing_rt_column")):
        result["status"] = "not_usable_as_primary_feature_table"
    elif flags:
        result["status"] = "usable_with_limitations"
    else:
        result["status"] = "usable_primary_feature_table"
    return result


def conversion_summary(audit: dict[str, Any]) -> dict[str, Any]:
    mzml = audit.get("mzml") if isinstance(audit.get("mzml"), dict) else {}
    mgf = audit.get("mgf") if isinstance(audit.get("mgf"), dict) else {}
    evaluation = audit.get("evaluation") if isinstance(audit.get("evaluation"), dict) else {}
    return {
        "conversion_status": evaluation.get("status") or audit.get("status"),
        "raw_qa_grade": evaluation.get("raw_qa_grade") or audit.get("raw_qa_grade"),
        "mzml_ms1_count": mzml.get("ms1_count") or audit.get("mzml_ms1_count"),
        "mzml_ms2_count": mzml.get("ms2_count") or audit.get("mzml_ms2_count"),
        "mgf_ms2_count": mgf.get("spectra_total") or audit.get("mgf_ms2_spectra"),
        "mgf_pepmass_to_mzml_precursor_match_ratio": evaluation.get("mgf_pepmass_to_mzml_precursor_match_ratio"),
        "flags": evaluation.get("flags") or audit.get("flags") or [],
    }


def tool_status(tools_dir: Path | None) -> dict[str, Any]:
    return {
        "msdial_console": find_paths(["MSDIALCUI.exe", "MsdialConsoleApp.exe"], tools_dir),
        "mzmine_console": find_paths(["mzmine_console.exe"], tools_dir),
        "mzmine_gui": find_paths(["mzmine.exe"], tools_dir),
        "openms_featurefinder_metabo": find_paths(["FeatureFinderMetabo.exe", "FeatureFinderMetabo"], tools_dir),
        "openms_textexporter": find_paths(["TextExporter.exe", "TextExporter"], tools_dir),
    }


def choose_route(
    feature_tables: list[dict[str, Any]],
    tools: dict[str, Any],
    mzml: Path | None,
    mgf: Path | None,
    metadata: Path | None,
    conversion: dict[str, Any],
    msdial_method: Path | None,
    mzmine_batch: Path | None,
    openms_featurexml: Path | None,
    feature_run_report: dict[str, Any],
) -> dict[str, Any]:
    blocked_claims: list[str] = []
    warnings: list[str] = []
    required_next: list[str] = []
    commands: list[str] = []

    usable_tables = [
        table
        for table in feature_tables
        if table["status"] in {"usable_primary_feature_table", "usable_with_limitations"}
    ]
    if usable_tables:
        selected = usable_tables[0]
        if selected["status"] == "usable_with_limitations":
            warnings.extend(selected["flags"])
        if not metadata:
            warnings.append("metadata_missing_feature_table_qc_not_run")
            blocked_claims.append("feature_table_without_qc_audit")
            required_next.append("Provide metadata with sample/blank/QC columns or run feature-table QC with available metadata.")
        return {
            "selected_route": "existing_feature_table",
            "route_status": "feature_table_ready",
            "processing_strength": "feature_table_route",
            "processing_confidence": 95 if metadata else 85,
            "selected_feature_table": selected["path"],
            "warnings": warnings,
            "blocked_claims": sorted(set(blocked_claims)),
            "required_next": required_next,
            "recommended_commands": commands,
        }

    run_summary = feature_run_report.get("summary") if isinstance(feature_run_report.get("summary"), dict) else {}
    if run_summary.get("any_feature_table_output"):
        warnings.append("feature_extraction_run_found_outputs_but_no_feature_table_argument_was_passed")
        required_next.append("Pass exported feature tables with --feature-table and rerun this planner.")

    if openms_featurexml and openms_featurexml.exists():
        commands.append(
            f"python convert_openms_featurexml_to_csv.py --featurexml {openms_featurexml} --out <analysis\\feature_processing\\openms_features.csv>"
        )
        return {
            "selected_route": "openms_featurexml_conversion_required",
            "route_status": "feature_table_conversion_required",
            "processing_strength": "openms_featurexml_route",
            "processing_confidence": 72,
            "selected_feature_table": "",
            "warnings": warnings,
            "blocked_claims": ["feature_table_without_qc_audit"],
            "required_next": required_next + ["Convert OpenMS featureXML to CSV, then rerun with --feature-table."],
            "recommended_commands": commands,
        }

    raw_qa_grade = str(conversion.get("raw_qa_grade") or "").lower()
    conversion_status = str(conversion.get("conversion_status") or "").lower()
    mzml_usable = bool(mzml and mzml.exists() and conversion_status != "fail" and raw_qa_grade != "raw_qa_fail")
    mgf_usable = bool(mgf and mgf.exists())

    if mzml_usable and tools["msdial_console"] and msdial_method and msdial_method.exists():
        commands.append(
            f"python run_primary_feature_extraction.py --input-dir <mzML_folder> --tools-dir <tools> --out-dir <analysis\\feature_extraction> --msdial-method {msdial_method} --run-msdial"
        )
        required_next.append("Run MS-DIAL and pass the exported feature table back with --feature-table.")
        return {
            "selected_route": "msdial_feature_extraction_ready_to_run",
            "route_status": "feature_extraction_configured",
            "processing_strength": "mzml_feature_extraction_configured",
            "processing_confidence": 80,
            "selected_feature_table": "",
            "warnings": warnings + ["msdial_available_and_method_file_supplied_but_feature_table_not_yet_audited"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mzml_usable and (tools["mzmine_console"] or tools["mzmine_gui"]) and mzmine_batch and mzmine_batch.exists():
        commands.append(
            f"python run_primary_feature_extraction.py --input-dir <mzML_folder> --tools-dir <tools> --out-dir <analysis\\feature_extraction> --mzmine-batch {mzmine_batch} --run-mzmine"
        )
        required_next.append("Run MZmine and pass the exported feature table back with --feature-table.")
        return {
            "selected_route": "mzmine_feature_extraction_ready_to_run",
            "route_status": "feature_extraction_configured",
            "processing_strength": "mzml_feature_extraction_configured",
            "processing_confidence": 78,
            "selected_feature_table": "",
            "warnings": warnings + ["mzmine_available_and_batch_file_supplied_but_feature_table_not_yet_audited"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mzml_usable and tools["msdial_console"]:
        commands.append(
            "Run MS-DIAL console or GUI with a validated LC-MS method/project, then export an aligned feature table and .mdpeak outputs. Use run_primary_feature_extraction.py only after --msdial-method is supplied."
        )
        required_next.append("MS-DIAL method/project parameters are required before claiming an MS-DIAL feature table.")
        return {
            "selected_route": "msdial_feature_extraction_pending",
            "route_status": "feature_extraction_required",
            "processing_strength": "mzml_feature_extraction_pending",
            "processing_confidence": 75,
            "selected_feature_table": "",
            "warnings": warnings + ["msdial_available_but_feature_table_not_exported"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mzml_usable and (tools["mzmine_console"] or tools["mzmine_gui"]):
        commands.append(
            "Run MZmine with a validated batch XML, then export the feature table with RT, m/z, area/intensity, and MS2 links."
        )
        required_next.append("MZmine batch XML must be supplied or generated and validated before using MZmine as evidence.")
        return {
            "selected_route": "mzmine_feature_extraction_pending",
            "route_status": "feature_extraction_required",
            "processing_strength": "mzml_feature_extraction_pending",
            "processing_confidence": 70,
            "selected_feature_table": "",
            "warnings": warnings + ["mzmine_available_but_valid_batch_or_feature_table_missing"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mzml_usable and (tools["openms_featurefinder_metabo"] or tools["openms_textexporter"]):
        required_next.append("Configure and validate OpenMS FeatureFinderMetabo parameters, export featureXML, then convert/audit it.")
        return {
            "selected_route": "openms_feature_extraction_pending",
            "route_status": "feature_extraction_required",
            "processing_strength": "mzml_feature_extraction_pending",
            "processing_confidence": 65,
            "selected_feature_table": "",
            "warnings": warnings + ["openms_available_but_featurexml_or_valid_parameters_missing"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mzml_usable:
        required_next.append("Install or configure MS-DIAL, MZmine, or OpenMS feature extraction before paper-grade annotation.")
        return {
            "selected_route": "mzml_present_no_feature_extractor_ready",
            "route_status": "feature_extraction_required",
            "processing_strength": "mzml_plus_mgf_route",
            "processing_confidence": 60,
            "selected_feature_table": "",
            "warnings": ["mzml_available_but_no_feature_table_or_configured_extractor"],
            "blocked_claims": ["feature_table_without_qc_audit", "final_paper_grade_table_without_chromatographic_review"],
            "required_next": required_next,
            "recommended_commands": commands,
        }

    if mgf_usable:
        return {
            "selected_route": "mgf_fallback",
            "route_status": "screening_only",
            "processing_strength": "mgf_screening_only",
            "processing_confidence": 45,
            "selected_feature_table": "",
            "warnings": ["mgf_only_final_table_risk"],
            "blocked_claims": ["final_paper_grade_table_without_chromatographic_review"],
            "required_next": ["Generate mzML and a feature table before manuscript-main promotion."],
            "recommended_commands": commands,
        }

    return {
        "selected_route": "blocked_no_usable_processing_input",
        "route_status": "blocked",
        "processing_strength": "blocked_processing",
        "processing_confidence": 0,
        "selected_feature_table": "",
        "warnings": ["no_feature_table_no_mzml_no_mgf"],
        "blocked_claims": ["feature_extraction", "msms_screening", "final_paper_grade_table_without_chromatographic_review"],
        "required_next": ["Provide a feature table, mzML, or MGF."],
        "recommended_commands": commands,
    }


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    fields = ["path", "exists", "status", "flags", "rt_columns", "mz_columns", "area_columns", "ms2_columns", "id_columns"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            hits = row.get("column_hits", {})
            writer.writerow(
                {
                    "path": row.get("path", ""),
                    "exists": row.get("exists", ""),
                    "status": row.get("status", ""),
                    "flags": ";".join(row.get("flags", [])),
                    "rt_columns": ";".join(hits.get("rt_columns", [])),
                    "mz_columns": ";".join(hits.get("mz_columns", [])),
                    "area_columns": ";".join(hits.get("area_columns", [])),
                    "ms2_columns": ";".join(hits.get("ms2_columns", [])),
                    "id_columns": ";".join(hits.get("id_columns", [])),
                }
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan the strongest primary LC-MS feature-extraction route.")
    parser.add_argument("--mzml", type=Path, help="Converted mzML path.")
    parser.add_argument("--mgf", type=Path, help="Converted MS2 MGF path.")
    parser.add_argument("--conversion-audit", type=Path, help="dual_conversion_audit.json.")
    parser.add_argument("--feature-table", action="append", default=[], type=Path, help="Existing vendor/MS-DIAL/MZmine feature table CSV. Repeatable.")
    parser.add_argument("--metadata", type=Path, help="Optional metadata CSV for feature-table QC.")
    parser.add_argument("--msdial-method", type=Path, help="Validated MS-DIAL LC-MS method file.")
    parser.add_argument("--mzmine-batch", type=Path, help="Validated MZmine batch XML.")
    parser.add_argument("--openms-featurexml", type=Path, help="Existing OpenMS featureXML output.")
    parser.add_argument("--feature-run-report", type=Path, help="primary_feature_extraction_run.json from run_primary_feature_extraction.py.")
    parser.add_argument("--tools-dir", type=Path, default=Path("tools"))
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    conversion = conversion_summary(read_json(args.conversion_audit))
    feature_run_report = read_json(args.feature_run_report)
    tools = tool_status(args.tools_dir)
    feature_tables = [audit_feature_table(path) for path in args.feature_table]
    decision = choose_route(
        feature_tables,
        tools,
        args.mzml,
        args.mgf,
        args.metadata,
        conversion,
        args.msdial_method,
        args.mzmine_batch,
        args.openms_featurexml,
        feature_run_report,
    )

    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "mzml": str(args.mzml) if args.mzml else "",
            "mgf": str(args.mgf) if args.mgf else "",
            "conversion_audit": str(args.conversion_audit) if args.conversion_audit else "",
            "metadata": str(args.metadata) if args.metadata else "",
            "msdial_method": str(args.msdial_method) if args.msdial_method else "",
            "mzmine_batch": str(args.mzmine_batch) if args.mzmine_batch else "",
            "openms_featurexml": str(args.openms_featurexml) if args.openms_featurexml else "",
            "feature_run_report": str(args.feature_run_report) if args.feature_run_report else "",
            "tools_dir": str(args.tools_dir),
        },
        "conversion_summary": conversion,
        "feature_run_report_summary": feature_run_report.get("summary", {}) if feature_run_report else {},
        "tool_status": tools,
        "feature_table_audits": feature_tables,
        "decision": decision,
    }
    (args.out_dir / "primary_feature_processing_plan.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    write_csv(feature_tables, args.out_dir / "feature_table_structure_audit.csv")
    with (args.out_dir / "primary_feature_processing_plan.md").open("w", encoding="utf-8") as handle:
        handle.write("# Primary Feature Processing Plan\n\n")
        handle.write(f"- selected_route: {decision['selected_route']}\n")
        handle.write(f"- route_status: {decision['route_status']}\n")
        handle.write(f"- processing_strength: {decision['processing_strength']}\n")
        handle.write(f"- processing_confidence: {decision['processing_confidence']}\n")
        handle.write(f"- selected_feature_table: {decision['selected_feature_table'] or 'none'}\n")
        handle.write(f"- warnings: {', '.join(decision['warnings']) or 'none'}\n")
        handle.write(f"- blocked_claims: {', '.join(decision['blocked_claims']) or 'none'}\n")
        handle.write("\n## Required Next\n\n")
        for item in decision["required_next"]:
            handle.write(f"- {item}\n")
        handle.write("\n## Tool Status\n\n")
        for key, paths in tools.items():
            handle.write(f"- {key}: {'found' if paths else 'not_found'}")
            if paths:
                handle.write(f" ({paths[0]})")
            handle.write("\n")
    print(json.dumps(decision, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
