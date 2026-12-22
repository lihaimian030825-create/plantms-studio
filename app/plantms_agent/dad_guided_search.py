from __future__ import annotations

import csv
import json
import re
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DadTargetClass:
    target_id: str
    label_cn: str
    label_en: str
    default_polarities: tuple[str, ...]
    wavelengths_nm: tuple[int, ...]
    wavelength_range_nm: str
    evidence_role: str
    caveat: str


DAD_TARGET_CATALOG: tuple[DadTargetClass, ...] = (
    DadTargetClass(
        "anthocyanins",
        "花色苷/红紫色素",
        "anthocyanins and red-purple pigments",
        ("POS",),
        (520,),
        "500-540",
        "visible-band support for colored anthocyanin-like candidates",
        "520 nm supports a pigment class, not an exact compound name.",
    ),
    DadTargetClass(
        "phenolics_280",
        "酚类/多酚通用",
        "phenolics and broad polyphenols",
        ("NEG", "POS"),
        (280,),
        "260-290",
        "broad aromatic/polyphenol support",
        "280 nm is broad and non-specific.",
    ),
    DadTargetClass(
        "flavanols_tannins",
        "黄烷醇/单宁",
        "flavan-3-ols and tannins",
        ("NEG",),
        (280,),
        "270-290",
        "supports catechin/procyanidin/tannin-like targets",
        "MS2 is required to separate oligomers and isomers.",
    ),
    DadTargetClass(
        "hydroxycinnamic_acids",
        "羟基肉桂酸类",
        "hydroxycinnamic acids",
        ("NEG",),
        (320, 325),
        "310-335",
        "supports caffeoyl/feruloyl/p-coumaroyl acid-like targets",
        "RT and diagnostic fragments are required for exact calls.",
    ),
    DadTargetClass(
        "flavonols",
        "黄酮醇",
        "flavonols",
        ("NEG", "POS"),
        (350, 360),
        "340-380",
        "supports quercetin/kaempferol/myricetin-like targets",
        "Glycoside position and isomer names need MS2 and RT anchors.",
    ),
    DadTargetClass(
        "flavanones_flavones",
        "黄烷酮/黄酮",
        "flavanones and flavones",
        ("NEG", "POS"),
        (280, 330),
        "270-290; 320-350",
        "supports citrus-like flavanone/flavone candidates",
        "Class support is stronger than exact-name support.",
    ),
    DadTargetClass(
        "coumarins",
        "香豆素类",
        "coumarins",
        ("NEG", "POS"),
        (320, 350),
        "310-360",
        "supports coumarin-like targets",
        "Many coumarins need MS2 for substitution-pattern evidence.",
    ),
    DadTargetClass(
        "carotenoids",
        "类胡萝卜素",
        "carotenoids",
        ("POS",),
        (450,),
        "430-470",
        "visible-band support for carotenoid-like colored compounds",
        "Standard LC-MS/MS metabolite settings may miss nonpolar carotenoids.",
    ),
    DadTargetClass(
        "chlorophylls",
        "叶绿素/脱镁叶绿素",
        "chlorophylls and pheophytins",
        ("POS",),
        (430, 660),
        "400-440; 640-670",
        "visible-band support for chlorophyll-like pigments",
        "Pigment evidence must not be merged with unrelated coeluting MS peaks.",
    ),
)


def catalog_rows() -> list[dict[str, Any]]:
    return [asdict(item) for item in DAD_TARGET_CATALOG]


def split_values(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]


def target_class_ids() -> tuple[str, ...]:
    return tuple(item.target_id for item in DAD_TARGET_CATALOG)


def normalize_target_ids(values: list[str]) -> list[str]:
    normalized = [value.strip().lower() for value in values if value.strip()]
    if not normalized or "all" in normalized:
        return list(target_class_ids())
    valid = set(target_class_ids())
    return [value for value in normalized if value in valid]


def select_catalog(polarity: str, target_ids: list[str], wavelengths: list[str]) -> list[DadTargetClass]:
    polarity = polarity.upper()
    target_set = set(normalize_target_ids(target_ids))
    wavelength_set = {int(float(item)) for item in wavelengths if _is_number(item)}
    selected: list[DadTargetClass] = []
    for item in DAD_TARGET_CATALOG:
        target_hit = item.target_id.lower() in target_set
        polarity_hit = polarity in item.default_polarities or not item.default_polarities
        wavelength_hit = not wavelength_set or bool(wavelength_set.intersection(item.wavelengths_nm))
        if target_hit and polarity_hit and wavelength_hit:
            selected.append(item)
    return selected


def build_dad_guided_plan(payload: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    polarity = str(payload.get("polarity", "")).strip().upper()
    mode = str(payload.get("discovery_scope", payload.get("dad_mode", "ms_first"))).strip() or "ms_first"
    wavelengths = split_values(str(payload.get("dad_wavelengths", "")))
    target_ids = split_values(
        str(payload.get("target_compound_classes", payload.get("dad_targets", "all")))
    )
    normalized_target_ids = normalize_target_ids(target_ids)
    selected = select_catalog(polarity, target_ids, wavelengths)
    requested_wavelengths = sorted({int(float(value)) for value in wavelengths if _is_number(value)})

    catalog_csv = out_dir / "dad_wavelength_target_catalog.csv"
    _write_csv(catalog_csv, catalog_rows())

    plan_rows = []
    for item in selected:
        for wavelength in item.wavelengths_nm:
            if wavelengths and str(wavelength) not in {str(int(float(v))) for v in wavelengths if _is_number(v)}:
                continue
            plan_rows.append(
                {
                    "target_id": item.target_id,
                    "label_cn": item.label_cn,
                    "label_en": item.label_en,
                    "polarity": polarity,
                    "wavelength_nm": wavelength,
                    "wavelength_range_nm": item.wavelength_range_nm,
                    "evidence_role": item.evidence_role,
                    "caveat": item.caveat,
                    "sequence": "detect_dad_peak_then_link_rt_to_ms1_then_link_ms2",
                }
            )
    covered_wavelengths = {int(row["wavelength_nm"]) for row in plan_rows}
    unmatched_wavelengths = [value for value in requested_wavelengths if value not in covered_wavelengths]
    for wavelength in unmatched_wavelengths:
        plan_rows.append(
            {
                "target_id": "",
                "label_cn": "未分类选定波长",
                "label_en": "unclassified selected wavelength",
                "polarity": polarity,
                "wavelength_nm": wavelength,
                "wavelength_range_nm": f"{wavelength:g} nm selected XWC",
                "evidence_role": "selected_wavelength_peak_search",
                "caveat": "No class-specific catalog match; retain peaks and assign class only from MS evidence.",
                "sequence": "detect_dad_peak_then_link_rt_to_ms1_then_link_ms2",
            }
        )
    plan_csv = out_dir / "dad_guided_search_plan.csv"
    _write_csv(plan_csv, plan_rows)

    dad_csv = str(payload.get("dad_chromatogram", "")).strip()
    feature_table = str(payload.get("ms_feature_table", "")).strip()
    mgf = str(payload.get("mgf", "")).strip()
    peak_audit_path = ""
    peak_summary: dict[str, Any] = {
        "status": "blocked_missing_input",
        "reason": "dad_chromatogram_csv_not_supplied",
        "peak_count": 0,
    }
    ms1_link_path = ""
    ms1_link_summary: dict[str, Any] = {"status": "not_run_missing_dad_peak_or_feature_table"}
    ms2_link_path = ""
    ms2_link_summary: dict[str, Any] = {"status": "not_run_missing_ms1_link_or_mgf"}
    if dad_csv and plan_rows:
        peak_audit_path = str(out_dir / "dad_peak_audit.csv")
        classes_by_wavelength: dict[int, list[DadTargetClass]] = {}
        for item in selected:
            for wavelength in item.wavelengths_nm:
                if not wavelengths or wavelength in {int(float(value)) for value in wavelengths if _is_number(value)}:
                    classes_by_wavelength.setdefault(wavelength, []).append(item)
        peak_summary = detect_dad_peaks(
            Path(dad_csv),
            Path(peak_audit_path),
            sorted({int(row["wavelength_nm"]) for row in plan_rows}),
            classes_by_wavelength,
        )
        if feature_table and peak_summary.get("status") == "complete_dad_peak_audit":
            ms1_link_path = str(out_dir / "dad_ms1_feature_link_audit.csv")
            ms1_link_summary = link_dad_peaks_to_ms1_features(Path(peak_audit_path), Path(feature_table), Path(ms1_link_path))
            if mgf and ms1_link_summary.get("status") == "complete_dad_ms1_link_audit":
                ms2_link_path = str(out_dir / "dad_ms1_ms2_link_audit.csv")
                ms2_link_summary = link_dad_ms1_features_to_mgf(Path(ms1_link_path), Path(mgf), Path(ms2_link_path))

    route_status = "complete_dad_guided_route"
    if not plan_rows:
        route_status = "blocked_no_class_wavelength_overlap"
    elif peak_summary.get("status") == "blocked_missing_input":
        route_status = "blocked_missing_input"
    elif peak_summary.get("status") != "complete_dad_peak_audit":
        route_status = "blocked_missing_artifact"
    summary = {
        "status": route_status,
        "discovery_scope": mode,
        "polarity": polarity,
        "requested_target_classes": normalized_target_ids,
        "selected_target_count": len({row["target_id"] for row in plan_rows if row["target_id"]}),
        "selected_wavelengths_nm": sorted({row["wavelength_nm"] for row in plan_rows}),
        "class_unmatched_selected_wavelengths_nm": unmatched_wavelengths,
        "catalog_csv": str(catalog_csv),
        "plan_csv": str(plan_csv),
        "dad_peak_audit_csv": peak_audit_path,
        "dad_peak_summary": peak_summary,
        "dad_ms1_feature_link_audit_csv": ms1_link_path,
        "dad_ms1_feature_link_summary": ms1_link_summary,
        "dad_ms1_ms2_link_audit_csv": ms2_link_path,
        "dad_ms1_ms2_link_summary": ms2_link_summary,
        "hard_rule": "DAD peaks are targets or supporting evidence; MS1-MS2 same-peak evidence is still required.",
    }
    summary_json = out_dir / "dad_guided_search_summary.json"
    summary_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def detect_dad_peaks(
    dad_csv: Path,
    out_csv: Path,
    wavelengths: list[int],
    classes_by_wavelength: dict[int, list[DadTargetClass]] | None = None,
) -> dict[str, Any]:
    if not dad_csv.exists():
        _write_csv(out_csv, [], _dad_peak_fields())
        return {"status": "blocked_missing_input", "reason": str(dad_csv), "peak_count": 0}
    rows = _read_csv(dad_csv)
    normalized = _normalize_dad_rows(rows, wavelengths)

    by_wavelength: dict[int, list[dict[str, float]]] = {}
    for row in normalized:
        by_wavelength.setdefault(int(row["wavelength_nm"]), []).append(row)

    peaks: list[dict[str, Any]] = []
    for wavelength, points in by_wavelength.items():
        points.sort(key=lambda item: item["rt_min"])
        intensities = [float(item["intensity"]) for item in points]
        threshold = _robust_threshold(intensities)
        for index in range(1, len(points) - 1):
            current = float(points[index]["intensity"])
            if current < threshold:
                continue
            if current >= float(points[index - 1]["intensity"]) and current >= float(points[index + 1]["intensity"]):
                start_index, end_index = _peak_boundaries(points, index, threshold)
                target_classes = (classes_by_wavelength or {}).get(wavelength, [])
                peaks.append(
                    {
                        "dad_peak_id": f"DAD_{wavelength}_{len(peaks) + 1}",
                        "wavelength_nm": wavelength,
                        "rt_apex_min": f"{float(points[index]['rt_min']):.4f}",
                        "rt_start_min": f"{float(points[start_index]['rt_min']):.4f}",
                        "rt_end_min": f"{float(points[end_index]['rt_min']):.4f}",
                        "apex_intensity": f"{current:.6g}",
                        "threshold": f"{threshold:.6g}",
                        "target_class_ids": ";".join(item.target_id for item in target_classes),
                        "target_class_labels_cn": ";".join(item.label_cn for item in target_classes),
                        "status": "dad_local_peak_detected",
                    }
                )
    _write_csv(out_csv, peaks, _dad_peak_fields())
    return {
        "status": "complete_dad_peak_audit",
        "input_csv": str(dad_csv),
        "output_csv": str(out_csv),
        "point_count": len(normalized),
        "peak_count": len(peaks),
        "wavelengths_nm": sorted(by_wavelength),
    }


def link_dad_peaks_to_ms1_features(dad_peak_csv: Path, feature_table_csv: Path, out_csv: Path, rt_tolerance_min: float = 0.20) -> dict[str, Any]:
    if not dad_peak_csv.exists() or not feature_table_csv.exists():
        _write_csv(out_csv, [], _dad_ms1_link_fields())
        return {"status": "blocked_missing_input", "link_count": 0}
    dad_peaks = _read_csv(dad_peak_csv)
    features = _read_csv(feature_table_csv)
    links: list[dict[str, Any]] = []
    for peak in dad_peaks:
        peak_rt = _first_float(peak, ["rt_apex_min", "rt_min"])
        if peak_rt is None:
            continue
        candidates: list[tuple[float, dict[str, str]]] = []
        for feature in features:
            feature_rt = _first_float(feature, ["rt_apex_min", "feature_rt_apex_min", "rt_min", "rt", "row retention time"])
            feature_mz = _first_float(feature, ["mz", "feature_mz", "precursor_mz", "row m/z"])
            if feature_rt is None or feature_mz is None:
                continue
            delta = abs(feature_rt - peak_rt)
            if delta <= rt_tolerance_min:
                candidates.append((delta, feature))
        candidates.sort(key=lambda item: (item[0], _first_float(item[1], ["mz", "feature_mz", "precursor_mz", "row m/z"]) or 0))
        if not candidates:
            links.append(
                {
                    "dad_peak_id": peak.get("dad_peak_id", ""),
                    "wavelength_nm": peak.get("wavelength_nm", ""),
                    "dad_rt_apex_min": peak.get("rt_apex_min", ""),
                    "target_class_ids": peak.get("target_class_ids", ""),
                    "target_class_labels_cn": peak.get("target_class_labels_cn", ""),
                    "link_status": "no_ms1_feature_in_rt_window",
                }
            )
            continue
        for rank, (delta, feature) in enumerate(candidates, 1):
            links.append(
                {
                    "dad_peak_id": peak.get("dad_peak_id", ""),
                    "wavelength_nm": peak.get("wavelength_nm", ""),
                    "dad_rt_apex_min": peak.get("rt_apex_min", ""),
                    "target_class_ids": peak.get("target_class_ids", ""),
                    "target_class_labels_cn": peak.get("target_class_labels_cn", ""),
                    "feature_id": _first_text(feature, ["feature_id", "id", "row id"]),
                    "feature_rt_apex_min": _first_text(feature, ["rt_apex_min", "feature_rt_apex_min", "rt_min", "rt", "row retention time"]),
                    "feature_mz": _first_text(feature, ["mz", "feature_mz", "precursor_mz", "row m/z"]),
                    "delta_rt_min": f"{delta:.4f}",
                    "coeluting_ms1_rank": rank,
                    "coeluting_ms1_count": len(candidates),
                    "link_status": "dad_peak_ms1_feature_rt_linked",
                }
            )
    _write_csv(out_csv, links, _dad_ms1_link_fields())
    return {
        "status": "complete_dad_ms1_link_audit",
        "output_csv": str(out_csv),
        "dad_peak_count": len(dad_peaks),
        "dad_peaks_with_ms1": len({row.get("dad_peak_id") for row in links if row.get("link_status") == "dad_peak_ms1_feature_rt_linked"}),
        "link_count": sum(1 for row in links if row.get("link_status") == "dad_peak_ms1_feature_rt_linked"),
    }


def link_dad_ms1_features_to_mgf(ms1_link_csv: Path, mgf: Path, out_csv: Path, ppm: float = 10, abs_da: float = 0.01, rt_tolerance_min: float = 0.20) -> dict[str, Any]:
    if not ms1_link_csv.exists() or not mgf.exists():
        _write_csv(out_csv, [], _dad_ms2_link_fields())
        return {"status": "blocked_missing_input", "link_count": 0}
    links = _read_csv(ms1_link_csv)
    spectra = _read_mgf_index(mgf)
    audited: list[dict[str, Any]] = []
    for row in links:
        feature_mz = _first_float(row, ["feature_mz"])
        feature_rt = _first_float(row, ["feature_rt_apex_min"])
        if row.get("link_status") != "dad_peak_ms1_feature_rt_linked" or feature_mz is None or feature_rt is None:
            out = dict(row)
            out["ms2_link_status"] = "no_ms1_link"
            audited.append(out)
            continue
        matches: list[tuple[float, float, float, dict[str, Any]]] = []
        for spectrum in spectra:
            precursor = spectrum.get("precursor_mz")
            rt_min = spectrum.get("rt_min")
            if precursor is None or rt_min is None:
                continue
            delta_da = abs(float(precursor) - feature_mz)
            delta_ppm = delta_da / feature_mz * 1_000_000
            delta_rt = abs(float(rt_min) - feature_rt)
            if delta_da <= abs_da and delta_ppm <= ppm and delta_rt <= rt_tolerance_min:
                score = delta_ppm + delta_rt * 100
                matches.append((score, delta_rt, delta_da, spectrum))
        matches.sort(key=lambda item: item[0])
        if not matches:
            out = dict(row)
            out["ms2_link_status"] = "no_ms2_in_mz_rt_window"
            audited.append(out)
            continue
        for rank, (_score, delta_rt, delta_da, spectrum) in enumerate(matches, 1):
            out = dict(row)
            out.update(
                {
                    "ms2_spectrum_index": spectrum.get("spectrum_index", ""),
                    "ms2_title": spectrum.get("title", ""),
                    "ms2_scans": spectrum.get("scans", ""),
                    "ms2_precursor_mz": f"{float(spectrum['precursor_mz']):.6f}",
                    "ms2_rt_min": f"{float(spectrum['rt_min']):.4f}",
                    "delta_mz_da": f"{delta_da:.6f}",
                    "delta_mz_ppm": f"{delta_da / feature_mz * 1_000_000:.4f}",
                    "delta_ms2_rt_min": f"{delta_rt:.4f}",
                    "ms2_match_rank": rank,
                    "ms2_match_count": len(matches),
                    "ms2_link_status": "dad_ms1_ms2_rt_mz_linked",
                }
            )
            audited.append(out)
    _write_csv(out_csv, audited, _dad_ms2_link_fields())
    return {
        "status": "complete_dad_ms1_ms2_link_audit",
        "output_csv": str(out_csv),
        "ms1_link_count": sum(1 for row in links if row.get("link_status") == "dad_peak_ms1_feature_rt_linked"),
        "ms2_link_count": sum(1 for row in audited if row.get("ms2_link_status") == "dad_ms1_ms2_rt_mz_linked"),
    }


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: Path, rows: list[dict[str, Any]], default_fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    if not fieldnames:
        fieldnames = list(default_fieldnames or [])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        if not fieldnames:
            handle.write("status\n")
            return
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _read_mgf_index(path: Path) -> list[dict[str, Any]]:
    spectra: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line.upper() == "BEGIN IONS":
                current = {"spectrum_index": len(spectra) + 1}
                continue
            if line.upper() == "END IONS":
                if current:
                    spectra.append(current)
                current = None
                continue
            if current is None or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.upper()
            if key == "PEPMASS":
                try:
                    current["precursor_mz"] = float(value.split()[0])
                except ValueError:
                    pass
            elif key == "RTINSECONDS":
                try:
                    current["rt_min"] = float(value) / 60
                except ValueError:
                    pass
            elif key == "RTINMINUTES":
                try:
                    current["rt_min"] = float(value)
                except ValueError:
                    pass
            elif key == "TITLE":
                current["title"] = value
            elif key == "SCANS":
                current["scans"] = value
    return spectra


def _first_float(row: dict[str, str], keys: list[str]) -> float | None:
    lowered = {key.lower(): value for key, value in row.items()}
    for key in keys:
        value = row.get(key)
        if value is None:
            value = lowered.get(key.lower())
        if value is None or str(value).strip() == "":
            continue
        try:
            return float(str(value).strip())
        except ValueError:
            continue
    return None


def _first_text(row: dict[str, str], keys: list[str]) -> str:
    lowered = {key.lower(): value for key, value in row.items()}
    for key in keys:
        if key in row and str(row[key]).strip():
            return str(row[key]).strip()
        value = lowered.get(key.lower())
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def _robust_threshold(values: list[float]) -> float:
    if not values:
        return 0.0
    median = statistics.median(values)
    deviations = [abs(value - median) for value in values]
    mad = statistics.median(deviations) if deviations else 0.0
    if mad > 0:
        return median + 6 * mad
    if len(values) > 1:
        spread = max(values) - min(values)
        return median + max(spread * 0.10, abs(median) * 0.01, 1e-12)
    return median


def _normalize_dad_rows(rows: list[dict[str, str]], wavelengths: list[int]) -> list[dict[str, float]]:
    requested = set(wavelengths)
    normalized: list[dict[str, float]] = []
    for row in rows:
        rt = _first_float(row, ["rt_min", "rt", "retention_time", "time_min", "Time"])
        if rt is None:
            continue
        wavelength = _first_float(row, ["wavelength_nm", "wavelength", "lambda_nm", "nm"])
        intensity = _first_float(row, ["intensity", "absorbance", "mAU", "value"])
        if wavelength is not None and intensity is not None:
            rounded = int(round(wavelength))
            if not requested or rounded in requested:
                normalized.append({"rt_min": rt, "wavelength_nm": rounded, "intensity": intensity})
            continue
        for key, value in row.items():
            column_wavelength = _wavelength_from_column(key)
            if column_wavelength is None or (requested and column_wavelength not in requested):
                continue
            try:
                column_intensity = float(str(value).strip())
            except (TypeError, ValueError):
                continue
            normalized.append(
                {"rt_min": rt, "wavelength_nm": column_wavelength, "intensity": column_intensity}
            )
    return normalized


def _wavelength_from_column(value: str) -> int | None:
    text = str(value or "").strip().lower()
    if text in {"rt", "rt_min", "retention_time", "time", "time_min"}:
        return None
    match = re.search(r"(?<!\d)(\d{3})(?:\s*nm)?(?!\d)", text)
    if not match:
        return None
    wavelength = int(match.group(1))
    return wavelength if 190 <= wavelength <= 800 else None


def _peak_boundaries(points: list[dict[str, float]], apex_index: int, threshold: float) -> tuple[int, int]:
    apex = float(points[apex_index]["intensity"])
    boundary_level = max(threshold, apex * 0.5)
    start = apex_index
    while start > 0 and float(points[start - 1]["intensity"]) >= boundary_level:
        start -= 1
    end = apex_index
    while end < len(points) - 1 and float(points[end + 1]["intensity"]) >= boundary_level:
        end += 1
    return start, end


def _dad_peak_fields() -> list[str]:
    return [
        "dad_peak_id", "wavelength_nm", "rt_apex_min", "rt_start_min", "rt_end_min",
        "apex_intensity", "threshold", "target_class_ids", "target_class_labels_cn", "status",
    ]


def _dad_ms1_link_fields() -> list[str]:
    return [
        "dad_peak_id", "wavelength_nm", "dad_rt_apex_min", "target_class_ids",
        "target_class_labels_cn", "feature_id", "feature_rt_apex_min", "feature_mz",
        "delta_rt_min", "coeluting_ms1_rank", "coeluting_ms1_count", "link_status",
    ]


def _dad_ms2_link_fields() -> list[str]:
    return _dad_ms1_link_fields() + [
        "ms2_spectrum_index", "ms2_title", "ms2_scans", "ms2_precursor_mz", "ms2_rt_min",
        "delta_mz_da", "delta_mz_ppm", "delta_ms2_rt_min", "ms2_match_rank", "ms2_match_count",
        "ms2_link_status",
    ]
