import argparse
import csv
import gzip
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from bisect import bisect_left


def open_text(path: Path):
    if path.suffix.lower() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("rt", encoding="utf-8", errors="replace")


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def safe_ratio(numerator: int | float | None, denominator: int | float | None) -> float | None:
    if denominator in (None, 0):
        return None
    if numerator is None:
        return None
    return float(numerator) / float(denominator)


def value_matches_any(value: float, sorted_values: list[float], tolerance_da: float) -> bool:
    if not sorted_values:
        return False
    idx = bisect_left(sorted_values, value)
    for nearby_idx in (idx - 1, idx, idx + 1):
        if 0 <= nearby_idx < len(sorted_values) and abs(sorted_values[nearby_idx] - value) <= tolerance_da:
            return True
    return False


def read_conversion_logs(log_dir: Path | None) -> dict:
    summary = {
        "log_dir": str(log_dir) if log_dir else "",
        "exists": bool(log_dir and log_dir.exists()),
        "files_checked": 0,
        "error_lines": [],
        "warning_lines": [],
        "failed_command_lines": [],
        "parse_error": None,
    }
    if not log_dir:
        return summary
    if not log_dir.exists():
        summary["parse_error"] = "log_dir_not_found"
        return summary

    error_pattern = re.compile(r"\b(error|exception|failed|failure|cannot|could not|unable|skipping)\b", re.IGNORECASE)
    warning_pattern = re.compile(r"\b(warn|warning)\b", re.IGNORECASE)
    for path in sorted(log_dir.glob("*.log")):
        summary["files_checked"] += 1
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line_number, line in enumerate(handle, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    record = f"{path.name}:{line_number}: {stripped[:240]}"
                    if error_pattern.search(stripped):
                        summary["error_lines"].append(record)
                    elif warning_pattern.search(stripped):
                        summary["warning_lines"].append(record)
                    if "failed - " in stripped.lower() or "failed:" in stripped.lower():
                        summary["failed_command_lines"].append(record)
        except Exception as exc:
            summary["parse_error"] = str(exc)
    summary["error_lines"] = summary["error_lines"][:50]
    summary["warning_lines"] = summary["warning_lines"][:50]
    summary["failed_command_lines"] = summary["failed_command_lines"][:50]
    return summary


def parse_mzml(mzml: Path, tic_csv: Path) -> dict:
    summary = {
        "file": str(mzml),
        "exists": mzml.exists(),
        "size_bytes": mzml.stat().st_size if mzml.exists() else 0,
        "spectra_total": 0,
        "ms1_count": 0,
        "ms2_count": 0,
        "unknown_ms_level_count": 0,
        "positive_scan_count": 0,
        "negative_scan_count": 0,
        "polarity_interpretation": "",
        "ms2_with_precursor_mz": 0,
        "ms2_missing_precursor_mz": 0,
        "ms2_missing_precursor_mz_ratio": None,
        "ms2_precursor_mz_min": None,
        "ms2_precursor_mz_max": None,
        "ms2_precursor_mz_sample": [],
        "_ms2_precursor_mz_values": [],
        "rt_min": None,
        "rt_max": None,
        "tic_points": 0,
        "parse_error": None,
    }
    if not mzml.exists():
        summary["parse_error"] = "mzML file not found"
        return summary

    tic_csv.parent.mkdir(parents=True, exist_ok=True)
    with tic_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["spectrum_index", "ms_level", "rt_min", "tic", "base_peak_intensity"])
        writer.writeheader()

        try:
            with open_text(mzml) as stream:
                context = ET.iterparse(stream, events=("end",))
                for _, elem in context:
                    if local_name(elem.tag) != "spectrum":
                        continue
                    summary["spectra_total"] += 1
                    ms_level = None
                    rt_min = None
                    tic = None
                    bpi = None
                    precursor_mz_values = []
                    for cv in elem.iter():
                        if local_name(cv.tag) != "cvParam":
                            continue
                        accession = cv.attrib.get("accession", "")
                        name = cv.attrib.get("name", "")
                        value = cv.attrib.get("value")
                        name_l = name.lower()
                        if accession == "MS:1000511" or name == "ms level":
                            parsed = parse_float(value)
                            ms_level = int(parsed) if parsed is not None else None
                        elif accession == "MS:1000016" or name == "scan start time":
                            parsed = parse_float(value)
                            if parsed is not None:
                                unit = (cv.attrib.get("unitName") or "").lower()
                                rt_min = parsed / 60.0 if "second" in unit else parsed
                        elif accession == "MS:1000285" or name == "total ion current":
                            tic = parse_float(value)
                        elif accession == "MS:1000505" or name == "base peak intensity":
                            bpi = parse_float(value)
                        elif accession == "MS:1000130" or name == "positive scan":
                            summary["positive_scan_count"] += 1
                        elif accession == "MS:1000129" or name == "negative scan":
                            summary["negative_scan_count"] += 1
                        elif accession in {"MS:1000744", "MS:1000827"} or name_l in {
                            "selected ion m/z",
                            "isolation window target m/z",
                        }:
                            parsed = parse_float(value)
                            if parsed is not None:
                                precursor_mz_values.append(parsed)

                    if ms_level == 1:
                        summary["ms1_count"] += 1
                    elif ms_level == 2:
                        summary["ms2_count"] += 1
                        if precursor_mz_values:
                            precursor_mz = precursor_mz_values[0]
                            summary["ms2_with_precursor_mz"] += 1
                            summary["_ms2_precursor_mz_values"].append(precursor_mz)
                            summary["ms2_precursor_mz_min"] = (
                                precursor_mz if summary["ms2_precursor_mz_min"] is None else min(summary["ms2_precursor_mz_min"], precursor_mz)
                            )
                            summary["ms2_precursor_mz_max"] = (
                                precursor_mz if summary["ms2_precursor_mz_max"] is None else max(summary["ms2_precursor_mz_max"], precursor_mz)
                            )
                            if len(summary["ms2_precursor_mz_sample"]) < 20:
                                summary["ms2_precursor_mz_sample"].append(precursor_mz)
                        else:
                            summary["ms2_missing_precursor_mz"] += 1
                    else:
                        summary["unknown_ms_level_count"] += 1

                    if rt_min is not None:
                        summary["rt_min"] = rt_min if summary["rt_min"] is None else min(summary["rt_min"], rt_min)
                        summary["rt_max"] = rt_min if summary["rt_max"] is None else max(summary["rt_max"], rt_min)

                    if tic is not None or bpi is not None:
                        summary["tic_points"] += 1
                        writer.writerow(
                            {
                                "spectrum_index": summary["spectra_total"],
                                "ms_level": ms_level if ms_level is not None else "",
                                "rt_min": f"{rt_min:.6f}" if rt_min is not None else "",
                                "tic": f"{tic:.6g}" if tic is not None else "",
                                "base_peak_intensity": f"{bpi:.6g}" if bpi is not None else "",
                            }
                        )
                    elem.clear()
        except Exception as exc:
            summary["parse_error"] = str(exc)
    summary["polarity_interpretation"] = interpret_polarity(
        summary["positive_scan_count"], summary["negative_scan_count"]
    )
    summary["ms2_missing_precursor_mz_ratio"] = safe_ratio(summary["ms2_missing_precursor_mz"], summary["ms2_count"])
    return summary


def parse_mzml_with_pymzml(mzml: Path) -> dict:
    summary = {
        "backend": "pymzml",
        "available": False,
        "spectra_total": 0,
        "ms1_count": 0,
        "ms2_count": 0,
        "unknown_ms_level_count": 0,
        "positive_scan_count": 0,
        "negative_scan_count": 0,
        "polarity_interpretation": "",
        "rt_min": None,
        "rt_max": None,
        "parse_error": None,
    }
    try:
        import pymzml
    except Exception as exc:
        summary["parse_error"] = f"pymzml_import_error: {exc}"
        return summary
    try:
        summary["available"] = True
        run = pymzml.run.Reader(str(mzml))
        for spectrum in run:
            summary["spectra_total"] += 1
            ms_level = getattr(spectrum, "ms_level", None)
            if ms_level == 1:
                summary["ms1_count"] += 1
            elif ms_level == 2:
                summary["ms2_count"] += 1
            else:
                summary["unknown_ms_level_count"] += 1
            try:
                rt_min = spectrum.scan_time_in_minutes()
            except Exception:
                rt_min = None
            if rt_min is not None:
                summary["rt_min"] = rt_min if summary["rt_min"] is None else min(summary["rt_min"], rt_min)
                summary["rt_max"] = rt_min if summary["rt_max"] is None else max(summary["rt_max"], rt_min)
            try:
                if spectrum.get("positive scan") is not None:
                    summary["positive_scan_count"] += 1
                if spectrum.get("negative scan") is not None:
                    summary["negative_scan_count"] += 1
            except Exception:
                pass
    except Exception as exc:
        summary["parse_error"] = str(exc)
    summary["polarity_interpretation"] = interpret_polarity(
        summary["positive_scan_count"], summary["negative_scan_count"]
    )
    return summary


def parse_mzml_with_pyopenms(mzml: Path) -> dict:
    summary = {
        "backend": "pyopenms",
        "available": False,
        "spectra_total": 0,
        "ms1_count": 0,
        "ms2_count": 0,
        "unknown_ms_level_count": 0,
        "positive_scan_count": "",
        "negative_scan_count": "",
        "polarity_interpretation": "",
        "rt_min": None,
        "rt_max": None,
        "parse_error": None,
    }
    try:
        import pyopenms as oms
    except Exception as exc:
        summary["parse_error"] = f"pyopenms_import_error: {exc}"
        return summary
    try:
        summary["available"] = True
        experiment = oms.MSExperiment()
        oms.MzMLFile().load(str(mzml), experiment)
        for spectrum in experiment:
            summary["spectra_total"] += 1
            ms_level = spectrum.getMSLevel()
            if ms_level == 1:
                summary["ms1_count"] += 1
            elif ms_level == 2:
                summary["ms2_count"] += 1
            else:
                summary["unknown_ms_level_count"] += 1
            rt_min = spectrum.getRT() / 60.0
            summary["rt_min"] = rt_min if summary["rt_min"] is None else min(summary["rt_min"], rt_min)
            summary["rt_max"] = rt_min if summary["rt_max"] is None else max(summary["rt_max"], rt_min)
    except Exception as exc:
        summary["parse_error"] = str(exc)
    return summary


def interpret_polarity(positive: int | str | None, negative: int | str | None) -> str:
    try:
        pos = int(positive or 0)
        neg = int(negative or 0)
    except Exception:
        return "not_checked"
    if pos > 0 and neg == 0:
        return "POS"
    if neg > 0 and pos == 0:
        return "NEG"
    if pos > 0 and neg > 0:
        return "MIXED"
    return "unknown"


def parse_mzml_structured(mzml: Path, backend: str) -> dict:
    if backend == "none":
        return {"backend": "none", "available": False, "parse_error": None}
    if backend == "pymzml":
        return parse_mzml_with_pymzml(mzml)
    if backend == "pyopenms":
        return parse_mzml_with_pyopenms(mzml)
    pymzml_summary = parse_mzml_with_pymzml(mzml)
    if pymzml_summary.get("available") and not pymzml_summary.get("parse_error"):
        return pymzml_summary
    pyopenms_summary = parse_mzml_with_pyopenms(mzml)
    pyopenms_summary["fallback_from"] = pymzml_summary
    return pyopenms_summary


def parse_mgf(mgf: Path) -> dict:
    summary = {
        "file": str(mgf),
        "exists": mgf.exists(),
        "size_bytes": mgf.stat().st_size if mgf.exists() else 0,
        "spectra_total": 0,
        "rt_min": None,
        "rt_max": None,
        "spectra_with_pepmass": 0,
        "spectra_with_invalid_pepmass": 0,
        "pepmass_mz_min": None,
        "pepmass_mz_max": None,
        "pepmass_mz_sample": [],
        "_pepmass_mz_values": [],
        "spectra_with_rt": 0,
        "empty_spectra": 0,
        "total_fragment_peaks": 0,
        "min_fragment_peaks": None,
        "max_fragment_peaks": None,
        "spectra_with_fewer_than_3_fragments": 0,
        "spectra_with_fewer_than_5_fragments": 0,
        "missing_pepmass_ratio": None,
        "missing_rt_ratio": None,
        "empty_spectra_ratio": None,
        "low_fragment_3_ratio": None,
        "low_fragment_5_ratio": None,
        "parse_error": None,
    }
    if not mgf.exists():
        summary["parse_error"] = "MGF file not found"
        return summary

    in_block = False
    fragment_count = 0
    try:
        with mgf.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                upper = line.upper()
                if upper == "BEGIN IONS":
                    in_block = True
                    fragment_count = 0
                    continue
                if upper == "END IONS":
                    if in_block:
                        summary["spectra_total"] += 1
                        if fragment_count == 0:
                            summary["empty_spectra"] += 1
                        if fragment_count < 3:
                            summary["spectra_with_fewer_than_3_fragments"] += 1
                        if fragment_count < 5:
                            summary["spectra_with_fewer_than_5_fragments"] += 1
                        summary["total_fragment_peaks"] += fragment_count
                        summary["min_fragment_peaks"] = (
                            fragment_count if summary["min_fragment_peaks"] is None else min(summary["min_fragment_peaks"], fragment_count)
                        )
                        summary["max_fragment_peaks"] = (
                            fragment_count if summary["max_fragment_peaks"] is None else max(summary["max_fragment_peaks"], fragment_count)
                        )
                    in_block = False
                    continue
                if not in_block or not line:
                    continue
                if upper.startswith("PEPMASS="):
                    pepmass = parse_float(line.split("=", 1)[1].split()[0])
                    if pepmass is None:
                        summary["spectra_with_invalid_pepmass"] += 1
                    else:
                        summary["spectra_with_pepmass"] += 1
                        summary["_pepmass_mz_values"].append(pepmass)
                        summary["pepmass_mz_min"] = pepmass if summary["pepmass_mz_min"] is None else min(summary["pepmass_mz_min"], pepmass)
                        summary["pepmass_mz_max"] = pepmass if summary["pepmass_mz_max"] is None else max(summary["pepmass_mz_max"], pepmass)
                        if len(summary["pepmass_mz_sample"]) < 20:
                            summary["pepmass_mz_sample"].append(pepmass)
                elif upper.startswith("RTINSECONDS="):
                    value = parse_float(line.split("=", 1)[1].split()[0])
                    if value is not None:
                        rt_min = value / 60.0
                        summary["spectra_with_rt"] += 1
                        summary["rt_min"] = rt_min if summary["rt_min"] is None else min(summary["rt_min"], rt_min)
                        summary["rt_max"] = rt_min if summary["rt_max"] is None else max(summary["rt_max"], rt_min)
                elif line[0].isdigit():
                    fragment_count += 1
    except Exception as exc:
        summary["parse_error"] = str(exc)
    total = summary["spectra_total"]
    summary["missing_pepmass_ratio"] = safe_ratio(total - summary["spectra_with_pepmass"], total)
    summary["missing_rt_ratio"] = safe_ratio(total - summary["spectra_with_rt"], total)
    summary["empty_spectra_ratio"] = safe_ratio(summary["empty_spectra"], total)
    summary["low_fragment_3_ratio"] = safe_ratio(summary["spectra_with_fewer_than_3_fragments"], total)
    summary["low_fragment_5_ratio"] = safe_ratio(summary["spectra_with_fewer_than_5_fragments"], total)
    return summary


def evaluate(mzml_summary: dict, mgf_summary: dict, log_summary: dict | None = None) -> dict:
    flags = []
    blocked_claims = []
    status = "ok"

    if not mzml_summary["exists"] or mzml_summary["size_bytes"] < 1000:
        flags.append("mzml_missing_or_too_small")
    if not mgf_summary["exists"] or mgf_summary["size_bytes"] < 1000:
        flags.append("mgf_missing_or_too_small")
    if mzml_summary.get("parse_error"):
        flags.append("mzml_parse_error")
    if mgf_summary.get("parse_error"):
        flags.append("mgf_parse_error")
    if mzml_summary["ms1_count"] == 0:
        flags.append("mzml_no_ms1")
    if mzml_summary["ms2_count"] == 0:
        flags.append("mzml_no_ms2")
        blocked_claims.append("msms_qualitative_identification")
    if (mzml_summary.get("ms2_missing_precursor_mz_ratio") or 0) > 0.05:
        flags.append("mzml_ms2_missing_precursor_mz_many")
        blocked_claims.append("precursor_ms1_ms2_linkage")
    if mgf_summary["spectra_total"] == 0:
        flags.append("mgf_no_ms2_spectra")
        blocked_claims.append("mgf_library_matching")
    pol = mzml_summary.get("polarity_interpretation")
    if pol in {"unknown", "MIXED"}:
        flags.append(f"mzml_polarity_{str(pol).lower()}")
    if mzml_summary["rt_min"] is None or mzml_summary["rt_max"] is None:
        flags.append("mzml_no_rt_range")
    if mzml_summary["tic_points"] == 0:
        flags.append("mzml_no_tic_bpc_points")

    ratio = None
    if mzml_summary["ms2_count"] and mgf_summary["spectra_total"]:
        ratio = mgf_summary["spectra_total"] / mzml_summary["ms2_count"]
        if ratio < 0.7 or ratio > 1.3:
            flags.append("mgf_mzml_ms2_count_mismatch")
            blocked_claims.append("complete_ms2_export")

    rt_delta_min = None
    rt_delta_max = None
    mgf_rt_within_mzml_range = None
    if mzml_summary["rt_min"] is not None and mgf_summary["rt_min"] is not None:
        rt_delta_min = abs(float(mzml_summary["rt_min"]) - float(mgf_summary["rt_min"]))
    if mzml_summary["rt_max"] is not None and mgf_summary["rt_max"] is not None:
        rt_delta_max = abs(float(mzml_summary["rt_max"]) - float(mgf_summary["rt_max"]))
    if (
        mzml_summary["rt_min"] is not None
        and mzml_summary["rt_max"] is not None
        and mgf_summary["rt_min"] is not None
        and mgf_summary["rt_max"] is not None
    ):
        tolerance_min = 0.5
        mgf_rt_within_mzml_range = (
            float(mgf_summary["rt_min"]) >= float(mzml_summary["rt_min"]) - tolerance_min
            and float(mgf_summary["rt_max"]) <= float(mzml_summary["rt_max"]) + tolerance_min
        )
        if not mgf_rt_within_mzml_range:
            flags.append("mgf_rt_outside_mzml_range")

    if (mgf_summary.get("missing_pepmass_ratio") or 0) > 0.05:
        flags.append("mgf_missing_pepmass_many")
        blocked_claims.append("precursor_based_library_matching")
    if mgf_summary.get("spectra_with_invalid_pepmass"):
        flags.append("mgf_invalid_pepmass_present")
        blocked_claims.append("precursor_based_library_matching")
    if (mgf_summary.get("missing_rt_ratio") or 0) > 0.20:
        flags.append("mgf_missing_rt_many")
    if (mgf_summary.get("empty_spectra_ratio") or 0) > 0.02:
        flags.append("mgf_empty_spectra_many")
    if (mgf_summary.get("low_fragment_3_ratio") or 0) > 0.20:
        flags.append("mgf_low_fragment_quality_many")
        blocked_claims.append("strong_ms2_fragment_evidence")

    pepmass_link_tolerance_da = 0.05
    pepmass_precursor_match_ratio = None
    mzml_precursors = sorted(float(v) for v in mzml_summary.get("_ms2_precursor_mz_values", []) if v is not None)
    mgf_pepmasses = [float(v) for v in mgf_summary.get("_pepmass_mz_values", []) if v is not None]
    if mzml_summary.get("ms2_count") and mgf_summary.get("spectra_with_pepmass"):
        if mzml_precursors:
            matched = sum(1 for value in mgf_pepmasses if value_matches_any(value, mzml_precursors, pepmass_link_tolerance_da))
            pepmass_precursor_match_ratio = safe_ratio(matched, len(mgf_pepmasses))
            if pepmass_precursor_match_ratio is not None and pepmass_precursor_match_ratio < 0.80:
                flags.append("mgf_pepmass_not_linked_to_mzml_precursors")
                blocked_claims.append("precursor_ms1_ms2_linkage")
        else:
            flags.append("mzml_ms2_precursor_not_auditable")
            blocked_claims.append("precursor_ms1_ms2_linkage")

    if log_summary:
        if log_summary.get("parse_error"):
            flags.append("conversion_log_parse_error")
        if log_summary.get("error_lines") or log_summary.get("failed_command_lines"):
            flags.append("conversion_logs_contain_errors")
        elif log_summary.get("warning_lines"):
            flags.append("conversion_logs_contain_warnings")

    if any(flag.endswith("parse_error") or flag in {"mzml_missing_or_too_small", "mgf_missing_or_too_small"} for flag in flags):
        status = "fail"
    elif any(flag in {"mzml_no_ms1", "mzml_no_ms2", "mgf_no_ms2_spectra", "conversion_logs_contain_errors"} for flag in flags):
        status = "fail"
    elif flags:
        status = "warning"

    raw_qa_grade = "raw_qa_pass"
    if status == "fail":
        raw_qa_grade = "raw_qa_fail"
    elif any(flag in flags for flag in {"mgf_mzml_ms2_count_mismatch", "mgf_low_fragment_quality_many", "mgf_missing_pepmass_many", "mzml_ms2_missing_precursor_mz_many", "mgf_pepmass_not_linked_to_mzml_precursors"}):
        raw_qa_grade = "raw_qa_warning_review_only"
    elif flags:
        raw_qa_grade = "raw_qa_warning"

    return {
        "status": status,
        "raw_qa_grade": raw_qa_grade,
        "flags": flags,
        "blocked_claims": sorted(set(blocked_claims)),
        "mgf_to_mzml_ms2_ratio": ratio,
        "mgf_pepmass_to_mzml_precursor_match_ratio": pepmass_precursor_match_ratio,
        "pepmass_link_tolerance_da": pepmass_link_tolerance_da,
        "rt_delta_min": rt_delta_min,
        "rt_delta_max": rt_delta_max,
        "mgf_rt_within_mzml_range": mgf_rt_within_mzml_range,
        "interpretation": interpret_status(status, flags),
    }


def interpret_status(status: str, flags: list[str]) -> str:
    if status == "ok":
        return "Dual conversion looks internally consistent enough for downstream feature extraction and MS2 screening."
    if status == "warning":
        return "Conversion can be used with caution; review flags before treating feature extraction as paper-grade."
    return "Conversion audit failed; do not use this conversion for final qualitative reporting until fixed."


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit mzML + MS2 MGF conversion completeness and consistency.")
    parser.add_argument("--mzml", required=True, help="Converted mzML file")
    parser.add_argument("--mgf", required=True, help="Converted MS2 MGF file")
    parser.add_argument("--out-dir", required=True, help="Output directory for audit files")
    parser.add_argument("--structured-backend", choices=["none", "auto", "pymzml", "pyopenms"], default="auto")
    parser.add_argument("--log-dir", help="Optional conversion log directory to scan for errors/warnings")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tic_csv = out_dir / "mzml_tic_bpc_points.csv"
    mzml_summary = parse_mzml(Path(args.mzml).resolve(), tic_csv)
    structured_mzml_summary = parse_mzml_structured(Path(args.mzml).resolve(), args.structured_backend)
    mgf_summary = parse_mgf(Path(args.mgf).resolve())
    log_summary = read_conversion_logs(Path(args.log_dir).resolve() if args.log_dir else None)
    evaluation = evaluate(mzml_summary, mgf_summary, log_summary)
    mzml_summary.pop("_ms2_precursor_mz_values", None)
    mgf_summary.pop("_pepmass_mz_values", None)
    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mzml": mzml_summary,
        "structured_mzml": structured_mzml_summary,
        "mgf": mgf_summary,
        "conversion_logs": log_summary,
        "evaluation": evaluation,
        "outputs": {"tic_bpc_csv": str(tic_csv)},
    }

    json_path = out_dir / "dual_conversion_audit.json"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")

    csv_path = out_dir / "dual_conversion_audit_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["metric", "value"])
        writer.writeheader()
        flat = {
            "status": evaluation["status"],
            "raw_qa_grade": evaluation["raw_qa_grade"],
            "flags": ";".join(evaluation["flags"]),
            "blocked_claims": ";".join(evaluation["blocked_claims"]),
            "mgf_to_mzml_ms2_ratio": evaluation["mgf_to_mzml_ms2_ratio"],
            "mgf_pepmass_to_mzml_precursor_match_ratio": evaluation["mgf_pepmass_to_mzml_precursor_match_ratio"],
            "pepmass_link_tolerance_da": evaluation["pepmass_link_tolerance_da"],
            "rt_delta_min": evaluation["rt_delta_min"],
            "rt_delta_max": evaluation["rt_delta_max"],
            "mzml_ms1_count": mzml_summary["ms1_count"],
            "mzml_ms2_count": mzml_summary["ms2_count"],
            "mzml_positive_scan_count": mzml_summary.get("positive_scan_count"),
            "mzml_negative_scan_count": mzml_summary.get("negative_scan_count"),
            "mzml_polarity_interpretation": mzml_summary.get("polarity_interpretation"),
            "mzml_ms2_with_precursor_mz": mzml_summary.get("ms2_with_precursor_mz"),
            "mzml_ms2_missing_precursor_mz": mzml_summary.get("ms2_missing_precursor_mz"),
            "mzml_ms2_missing_precursor_mz_ratio": mzml_summary.get("ms2_missing_precursor_mz_ratio"),
            "mzml_ms2_precursor_mz_min": mzml_summary.get("ms2_precursor_mz_min"),
            "mzml_ms2_precursor_mz_max": mzml_summary.get("ms2_precursor_mz_max"),
            "mzml_rt_min": mzml_summary["rt_min"],
            "mzml_rt_max": mzml_summary["rt_max"],
            "mzml_tic_points": mzml_summary["tic_points"],
            "structured_backend": structured_mzml_summary.get("backend"),
            "structured_ms1_count": structured_mzml_summary.get("ms1_count"),
            "structured_ms2_count": structured_mzml_summary.get("ms2_count"),
            "structured_positive_scan_count": structured_mzml_summary.get("positive_scan_count"),
            "structured_negative_scan_count": structured_mzml_summary.get("negative_scan_count"),
            "structured_polarity_interpretation": structured_mzml_summary.get("polarity_interpretation"),
            "structured_parse_error": structured_mzml_summary.get("parse_error"),
            "mgf_ms2_spectra": mgf_summary["spectra_total"],
            "mgf_rt_min": mgf_summary["rt_min"],
            "mgf_rt_max": mgf_summary["rt_max"],
            "mgf_spectra_with_pepmass": mgf_summary["spectra_with_pepmass"],
            "mgf_spectra_with_invalid_pepmass": mgf_summary["spectra_with_invalid_pepmass"],
            "mgf_pepmass_mz_min": mgf_summary["pepmass_mz_min"],
            "mgf_pepmass_mz_max": mgf_summary["pepmass_mz_max"],
            "mgf_spectra_with_rt": mgf_summary["spectra_with_rt"],
            "mgf_empty_spectra": mgf_summary["empty_spectra"],
            "mgf_missing_pepmass_ratio": mgf_summary["missing_pepmass_ratio"],
            "mgf_missing_rt_ratio": mgf_summary["missing_rt_ratio"],
            "mgf_empty_spectra_ratio": mgf_summary["empty_spectra_ratio"],
            "mgf_low_fragment_3_ratio": mgf_summary["low_fragment_3_ratio"],
            "mgf_low_fragment_5_ratio": mgf_summary["low_fragment_5_ratio"],
            "conversion_log_files_checked": log_summary["files_checked"],
            "conversion_log_error_count": len(log_summary["error_lines"]) + len(log_summary["failed_command_lines"]),
            "conversion_log_warning_count": len(log_summary["warning_lines"]),
        }
        for key, value in flat.items():
            writer.writerow({"metric": key, "value": "" if value is None else value})

    print(json.dumps(report, indent=2, ensure_ascii=True))
    if evaluation["status"] == "fail":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
