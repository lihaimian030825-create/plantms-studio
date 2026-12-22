#!/usr/bin/env python
"""Detect chromatographic MS1 features with the OpenMS metabolomics pipeline."""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from progress_io import ProgressWriter

oms: Any = None


def meta_float(feature: Any, key: str, default: float = 0.0) -> float:
    try:
        value = feature.getMetaValue(key)
        return float(value)
    except Exception:
        return default


def estimate_noise_threshold(
    experiment: Any,
    percentile: float,
    floor: float,
    max_scans: int,
) -> tuple[float, int]:
    ms1 = [spectrum for spectrum in experiment if spectrum.getMSLevel() == 1]
    if not ms1:
        return floor, 0
    stride = max(1, len(ms1) // max(max_scans, 1))
    samples: list[np.ndarray] = []
    for spectrum in ms1[::stride][:max_scans]:
        _mz, intensity = spectrum.get_peaks()
        positive = intensity[intensity > 0]
        if positive.size:
            samples.append(positive)
    if not samples:
        return floor, 0
    values = np.concatenate(samples)
    return max(floor, float(np.percentile(values, percentile))), int(values.size)


def filtered_ms1_experiment(experiment: Any, threshold: float) -> tuple[Any, int, int]:
    filtered = oms.MSExperiment()
    kept_points = 0
    scans = 0
    for spectrum in experiment:
        if spectrum.getMSLevel() != 1:
            continue
        mz, intensity = spectrum.get_peaks()
        mask = intensity >= threshold
        copied = oms.MSSpectrum(spectrum)
        copied.set_peaks((mz[mask], intensity[mask]))
        filtered.addSpectrum(copied)
        kept_points += int(mask.sum())
        scans += 1
    filtered.sortSpectra(True)
    return filtered, scans, kept_points


def build_ms1_cache(experiment: Any) -> list[tuple[float, Any, Any]]:
    cache: list[tuple[float, Any, Any]] = []
    for spectrum in experiment:
        if spectrum.getMSLevel() != 1:
            continue
        mz, intensity = spectrum.get_peaks()
        cache.append((float(spectrum.getRT()), mz, intensity))
    return cache


def score_eic_trace(
    times: list[float],
    intensities: list[float],
    expected_apex: float,
    *,
    min_points: int,
    min_snr: float,
) -> dict[str, Any]:
    if not intensities or max(intensities, default=0.0) <= 0:
        return {
            "status": "fail",
            "flags": ["flat_or_noise_only"],
            "apex_rt_seconds": expected_apex,
            "baseline": 0.0,
            "noise": 0.0,
            "snr": 0.0,
            "points_above_10pct": 0,
            "symmetry_ratio": 0.0,
            "local_maxima": 0,
        }
    values = np.asarray(intensities, dtype=float)
    rt_values = np.asarray(times, dtype=float)
    baseline = float(np.percentile(values, 20))
    differences = np.diff(values)
    mad_difference = float(np.median(np.abs(differences - np.median(differences)))) if differences.size else 0.0
    noise = max(1.0, mad_difference / 0.6745)
    apex_index = int(np.argmax(values))
    apex = float(values[apex_index])
    signal = max(0.0, apex - baseline)
    snr = signal / noise
    threshold = baseline + 0.10 * signal
    above = np.flatnonzero(values >= threshold)
    points_above = int(above.size)
    local_threshold = baseline + 0.30 * signal
    local_maxima = 0
    for idx in range(1, max(1, len(values) - 1)):
        if idx + 1 >= len(values):
            break
        if values[idx] >= local_threshold and values[idx] > values[idx - 1] and values[idx] >= values[idx + 1]:
            local_maxima += 1
    symmetry = 0.0
    if points_above >= 2:
        left = max(float(rt_values[apex_index] - rt_values[int(above[0])]), 1e-6)
        right = max(float(rt_values[int(above[-1])] - rt_values[apex_index]), 1e-6)
        symmetry = max(left, right) / min(left, right)
    flags: list[str] = []
    if points_above < min_points:
        flags.append("too_few_peak_points")
    if snr < min_snr:
        flags.append("low_signal_to_noise")
    if local_maxima > 1:
        flags.append("split_or_shoulder_peak")
    if symmetry > 3.0:
        flags.append("asymmetric_peak")
    apex_delta = abs(float(rt_values[apex_index]) - expected_apex)
    if apex_delta > 15.0:
        flags.append("feature_apex_trace_mismatch")
    fatal = {"flat_or_noise_only", "low_signal_to_noise"}
    status = "fail" if fatal.intersection(flags) else "review" if flags else "pass"
    return {
        "status": status,
        "flags": flags,
        "apex_rt_seconds": float(rt_values[apex_index]),
        "baseline": baseline,
        "noise": noise,
        "snr": snr,
        "points_above_10pct": points_above,
        "symmetry_ratio": symmetry,
        "local_maxima": local_maxima,
    }


def feature_eic_score(
    feature: Any,
    ms1_cache: list[tuple[float, Any, Any]],
    ms1_times: list[float] | None = None,
    *,
    ms1_mz_sorted: list[bool] | None = None,
    mass_error_ppm: float,
    mz_abs_tolerance: float,
    min_points: int,
    min_snr: float,
) -> dict[str, Any]:
    apex_rt = float(feature.getRT())
    width = max(float(feature.getWidth()), 5.0)
    start_rt = apex_rt - width
    end_rt = apex_rt + width
    hulls = feature.getConvexHulls()
    if hulls:
        box = feature.getConvexHull().getBoundingBox()
        # The feature's measured hull is the admissible interval. Expanding it
        # by an entire width can substitute a stronger neighbouring peak.
        start_rt = float(box.minPosition()[0])
        end_rt = float(box.maxPosition()[0])
    times_all = ms1_times if ms1_times is not None else [item[0] for item in ms1_cache]
    left = bisect.bisect_left(times_all, start_rt)
    right = bisect.bisect_right(times_all, end_rt)
    target_mz = float(feature.getMZ())
    tolerance = max(mz_abs_tolerance, target_mz * mass_error_ppm / 1_000_000.0)
    times: list[float] = []
    intensities: list[float] = []
    for offset, (rt, mz, intensity) in enumerate(ms1_cache[left:right]):
        times.append(rt)
        sorted_mz = ms1_mz_sorted is not None and ms1_mz_sorted[left + offset]
        intensities.append(eic_intensity_sum(mz, intensity, target_mz, tolerance, sorted_mz))
    return score_eic_trace(times, intensities, apex_rt, min_points=min_points, min_snr=min_snr)


def eic_intensity_sum(mz, intensity, target_mz, tolerance, sorted_mz=False):
    """Bound sorted scans first; retain the original exact boundary predicate.

    Unsorted scans use the original mask, without silently reordering peaks or
    changing floating-point summation order. The sorted flag is computed once
    per scan, never once per feature.
    """
    if sorted_mz:
        lower = np.nextafter(target_mz - tolerance, -np.inf)
        upper = np.nextafter(target_mz + tolerance, np.inf)
        left = int(np.searchsorted(mz, lower, side="left"))
        right = int(np.searchsorted(mz, upper, side="right"))
        mz, intensity = mz[left:right], intensity[left:right]
    mask = np.abs(mz - target_mz) <= tolerance
    return float(intensity[mask].sum()) if np.any(mask) else 0.0


def feature_row(feature: Any, index: int, peak_score: dict[str, Any] | None, detection_pass: str) -> dict[str, str]:
    rt_seconds = float(feature.getRT())
    rt_start = rt_seconds
    rt_end = rt_seconds
    mz_min = float(feature.getMZ())
    mz_max = float(feature.getMZ())
    hulls = feature.getConvexHulls()
    if hulls:
        box = feature.getConvexHull().getBoundingBox()
        rt_start = float(box.minPosition()[0])
        rt_end = float(box.maxPosition()[0])
        mz_min = float(box.minPosition()[1])
        mz_max = float(box.maxPosition()[1])
    width_seconds = max(float(feature.getWidth()), rt_end - rt_start, 0.0)
    feature_id = f"OPENMS_{index:06d}"
    mz = float(feature.getMZ())
    area = float(feature.getIntensity())
    height = meta_float(feature, "max_height", area)
    deferred = peak_score is None
    if deferred:
        # Formatting placeholders below are blanked before export; they must
        # never be interpreted as measured zero noise/SNR or a passed shape.
        peak_score = {"apex_rt_seconds": rt_seconds, "baseline": 0, "noise": 0, "snr": 0, "points_above_10pct": 0, "symmetry_ratio": 0, "local_maxima": 0, "status": "not_evaluated", "flags": ["deferred_by_group_screening_route"]}
    row = {
        "feature_id": feature_id,
        "rt_min": f"{rt_seconds / 60.0:.6f}",
        "rt_apex_min": f"{rt_seconds / 60.0:.6f}",
        "rt_start_min": f"{rt_start / 60.0:.6f}",
        "rt_end_min": f"{rt_end / 60.0:.6f}",
        "mz": f"{mz:.8f}",
        "precursor_mz": f"{mz:.8f}",
        "height": f"{height:.6g}",
        "area": f"{area:.6g}",
        "peak_width_min": f"{width_seconds / 60.0:.6f}",
        "charge": str(feature.getCharge()),
        "feature_quality": f"{float(feature.getOverallQuality()):.6g}",
        "mass_trace_count": str(int(meta_float(feature, "num_of_masstraces", 1))),
        "mz_min": f"{mz_min:.8f}",
        "mz_max": f"{mz_max:.8f}",
        "eic_apex_rt_min": f"{float(peak_score['apex_rt_seconds']) / 60.0:.6f}",
        "eic_baseline_estimate": f"{float(peak_score['baseline']):.6g}",
        "eic_noise_estimate": f"{float(peak_score['noise']):.6g}",
        "eic_signal_to_noise": f"{float(peak_score['snr']):.4f}",
        "eic_points_above_10pct": str(int(peak_score["points_above_10pct"])),
        "eic_symmetry_ratio": f"{float(peak_score['symmetry_ratio']):.4f}",
        "eic_local_maxima": str(int(peak_score["local_maxima"])),
        "peak_shape": str(peak_score["status"]),
        "peak_shape_flags": ";".join(str(value) for value in peak_score["flags"]),
        "feature_detection_status": f"openms_featurefindingmetabo_{peak_score['status']}",
        "feature_detection_source": "pyopenms_mass_trace_elution_peak_featurefindingmetabo",
        "feature_detection_pass": detection_pass,
    }
    if deferred:
        for key in row:
            if key.startswith("eic_"):
                row[key] = ""
    return row


def detect_feature_map(ms1: Any, args: argparse.Namespace, threshold: float, chrom_peak_snr: float) -> tuple[Any, int, int]:
    detector = oms.MassTraceDetection()
    detector_params = detector.getDefaults()
    detector_params.setValue("mass_error_ppm", args.mass_error_ppm)
    detector_params.setValue("noise_threshold_int", threshold)
    detector_params.setValue("chrom_peak_snr", chrom_peak_snr)
    detector_params.setValue("min_trace_length", args.min_trace_length_seconds)
    detector.setParameters(detector_params)
    traces: list[Any] = []
    detector.run(ms1, traces, 0)

    peak_detector = oms.ElutionPeakDetection()
    peak_params = peak_detector.getDefaults()
    peak_params.setValue("chrom_fwhm", args.chrom_fwhm_seconds)
    peak_params.setValue("chrom_peak_snr", chrom_peak_snr)
    peak_params.setValue("min_fwhm", args.min_fwhm_seconds)
    peak_params.setValue("max_fwhm", args.max_fwhm_seconds)
    peak_detector.setParameters(peak_params)
    elution_peaks: list[Any] = []
    peak_detector.detectPeaks(traces, elution_peaks)

    finder = oms.FeatureFindingMetabo()
    finder_params = finder.getDefaults()
    finder_params.setValue("chrom_fwhm", args.chrom_fwhm_seconds)
    finder_params.setValue("report_convex_hulls", "true")
    finder_params.setValue("remove_single_traces", "false")
    finder.setParameters(finder_params)
    feature_map = oms.FeatureMap()
    chromatograms: list[Any] = []
    finder.run(elution_peaks, feature_map, chromatograms)
    return feature_map, len(traces), len(elution_peaks)


def same_feature(left: Any, right: Any, ppm: float, rt_tolerance_seconds: float) -> bool:
    mz_left = float(left.getMZ())
    mz_right = float(right.getMZ())
    mz_window = min(mz_left, mz_right) * ppm / 1_000_000.0
    return abs(mz_left - mz_right) <= mz_window and abs(float(left.getRT()) - float(right.getRT())) <= rt_tolerance_seconds


def build_feature_neighbor_index(
    features: list[Any], *, mz_bin_width: float = 0.01, rt_bin_width_seconds: float = 6.0
) -> dict[tuple[int, int], list[Any]]:
    index: dict[tuple[int, int], list[Any]] = {}
    for feature in features:
        key = (
            math.floor(float(feature.getMZ()) / mz_bin_width),
            math.floor(float(feature.getRT()) / rt_bin_width_seconds),
        )
        index.setdefault(key, []).append(feature)
    return index


def indexed_same_feature_exists(
    feature: Any,
    index: dict[tuple[int, int], list[Any]],
    *,
    ppm: float,
    rt_tolerance_seconds: float,
    mz_bin_width: float = 0.01,
    rt_bin_width_seconds: float = 6.0,
) -> bool:
    mz = float(feature.getMZ())
    rt = float(feature.getRT())
    mz_bin = math.floor(mz / mz_bin_width)
    rt_bin = math.floor(rt / rt_bin_width_seconds)
    mz_radius = max(1, math.ceil(mz * ppm / 1_000_000.0 / mz_bin_width))
    rt_radius = max(1, math.ceil(rt_tolerance_seconds / rt_bin_width_seconds))
    for current_mz_bin in range(mz_bin - mz_radius, mz_bin + mz_radius + 1):
        for current_rt_bin in range(rt_bin - rt_radius, rt_bin + rt_radius + 1):
            for existing in index.get((current_mz_bin, current_rt_bin), []):
                if same_feature(feature, existing, ppm, rt_tolerance_seconds):
                    return True
    return False


def add_feature_to_neighbor_index(
    feature: Any,
    index: dict[tuple[int, int], list[Any]],
    *,
    mz_bin_width: float = 0.01,
    rt_bin_width_seconds: float = 6.0,
) -> None:
    key = (
        math.floor(float(feature.getMZ()) / mz_bin_width),
        math.floor(float(feature.getRT()) / rt_bin_width_seconds),
    )
    index.setdefault(key, []).append(feature)


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0]) if rows else [
        "feature_id", "rt_min", "rt_start_min", "rt_end_min", "mz", "height", "area"
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    global oms
    parser = argparse.ArgumentParser(description="Detect MS1 chromatographic features with pyOpenMS.")
    parser.add_argument("--mzml", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mass-error-ppm", type=float, default=20.0)
    parser.add_argument("--noise-threshold-int", type=float)
    parser.add_argument("--noise-percentile", type=float, default=90.0)
    parser.add_argument("--noise-floor", type=float, default=10.0)
    parser.add_argument("--noise-sample-scans", type=int, default=200)
    parser.add_argument("--chrom-peak-snr", type=float, default=3.0)
    parser.add_argument("--high-recall-noise-percentile", type=float, default=70.0)
    parser.add_argument("--high-recall-chrom-peak-snr", type=float, default=2.0)
    parser.add_argument("--disable-high-recall-pass", action="store_true")
    parser.add_argument("--min-trace-length-seconds", type=float, default=5.0)
    parser.add_argument("--chrom-fwhm-seconds", type=float, default=5.0)
    parser.add_argument("--min-fwhm-seconds", type=float, default=1.0)
    parser.add_argument("--max-fwhm-seconds", type=float, default=60.0)
    parser.add_argument("--peak-shape-min-points", type=int, default=5)
    parser.add_argument("--peak-shape-min-snr", type=float, default=3.0)
    parser.add_argument("--eic-mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--defer-eic-quality", action="store_true", help="Keep all detected features but leave peak-shape quality unmeasured; group screening only.")
    parser.add_argument("--skip-featurexml", action="store_true", help="Omit unused featureXML intermediate; CSV still contains every detected feature.")
    parser.add_argument("--execution-id", default="", help="Progress correlation token; has no effect on scientific results.")
    args = parser.parse_args()

    try:
        import pyopenms as openms
    except ImportError as exc:  # pragma: no cover - exercised by packaged preflight
        raise SystemExit("blocked_missing_pyopenms_dependency") from exc
    oms = openms

    args.out_dir.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    progress_writer = ProgressWriter(args.out_dir / "openms_progress.json")
    def stage_progress(stage, **counts):
        payload = {"execution_id": args.execution_id, "stage": stage, "elapsed_seconds": perf_counter() - started, **counts}
        progress_writer.publish(payload)
        print(json.dumps({"openms_progress": payload}), flush=True)
    stage_progress("load_ms1")
    experiment = oms.MSExperiment()
    reader = oms.MzMLFile()
    options = reader.getOptions()
    options.setMSLevels([1])
    reader.setOptions(options)
    reader.load(str(args.mzml), experiment)
    stage_progress("noise_and_ms1_filter", spectra=experiment.size())
    threshold, sampled_points = estimate_noise_threshold(
        experiment, args.noise_percentile, args.noise_floor, args.noise_sample_scans
    )
    if args.noise_threshold_int is not None:
        threshold = args.noise_threshold_int
    ms1, ms1_scans, retained_points = filtered_ms1_experiment(experiment, threshold)
    if not ms1_scans:
        raise SystemExit("blocked_missing_ms1_scans")

    stage_progress("standard_feature_detection")
    standard_map, standard_traces, standard_elution_peaks = detect_feature_map(ms1, args, threshold, args.chrom_peak_snr)
    feature_records: list[tuple[Any, str]] = [(feature, "standard_pass") for feature in standard_map]
    high_recall_threshold = threshold
    high_recall_traces = high_recall_elution_peaks = 0
    if not args.disable_high_recall_pass:
        stage_progress("high_recall_feature_detection", standard_features=len(feature_records))
        high_recall_threshold, _sampled = estimate_noise_threshold(
            experiment,
            args.high_recall_noise_percentile,
            args.noise_floor,
            args.noise_sample_scans,
        )
        high_recall_ms1, _high_scans, _high_points = filtered_ms1_experiment(experiment, high_recall_threshold)
        recall_map, high_recall_traces, high_recall_elution_peaks = detect_feature_map(
            high_recall_ms1,
            args,
            high_recall_threshold,
            args.high_recall_chrom_peak_snr,
        )
        neighbor_index = build_feature_neighbor_index([feature for feature, _source in feature_records])
        for feature in recall_map:
            if indexed_same_feature_exists(
                feature,
                neighbor_index,
                ppm=args.mass_error_ppm,
                rt_tolerance_seconds=6.0,
            ):
                continue
            feature_records.append((feature, "high_recall_rescue"))
            add_feature_to_neighbor_index(feature, neighbor_index)

    feature_map = None
    if not args.skip_featurexml:
        feature_map = oms.FeatureMap()
        for feature, _source in feature_records:
            feature_map.push_back(feature)
        feature_map.setUniqueIds()

    ms1_cache = [] if args.defer_eic_quality else build_ms1_cache(experiment)
    ms1_times = [item[0] for item in ms1_cache]
    ms1_mz_sorted = [bool(np.all(mz[:-1] <= mz[1:])) for _rt, mz, _intensity in ms1_cache]
    stage_progress("export_features_eic_deferred" if args.defer_eic_quality else "eic_quality", features=len(feature_records), scans=len(ms1_cache), sorted_scans=sum(ms1_mz_sorted))
    rows = []
    for index, (feature, detection_pass) in enumerate(feature_records, start=1):
        peak_score = None if args.defer_eic_quality else feature_eic_score(
            feature,
            ms1_cache,
            ms1_times,
            ms1_mz_sorted=ms1_mz_sorted,
            mass_error_ppm=args.mass_error_ppm,
            mz_abs_tolerance=args.eic_mz_abs_tolerance,
            min_points=args.peak_shape_min_points,
            min_snr=args.peak_shape_min_snr,
        )
        rows.append(feature_row(feature, index, peak_score, detection_pass))
        if index % 250 == 0:
            stage_progress("export_features_eic_deferred" if args.defer_eic_quality else "eic_quality", features=len(feature_records), completed=index)
    feature_csv = args.out_dir / "openms_features_standard.csv"
    feature_xml = args.out_dir / "openms_features.featureXML"
    write_csv(feature_csv, rows)
    if feature_map is not None:
        stage_progress("feature_xml_export", completed=len(rows))
        oms.FeatureXMLFile().store(str(feature_xml), feature_map)
    stage_progress("complete", completed=len(rows))
    manifest = {
        "status": "complete_openms_feature_table" if rows else "blocked_missing_artifact",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "pyopenms_version": oms.__version__,
        "mzml": str(args.mzml),
        "ms1_scans": ms1_scans,
        "loaded_ms_levels": [1],
        "eic_sorted_scan_index_count": sum(ms1_mz_sorted),
        "eic_unsorted_scan_fallback_count": len(ms1_mz_sorted) - sum(ms1_mz_sorted),
        "eic_quality_evaluated": not args.defer_eic_quality,
        "feature_xml_exported": feature_map is not None,
        "noise_threshold_int": threshold,
        "noise_threshold_source": "explicit" if args.noise_threshold_int is not None else "sampled_percentile",
        "noise_percentile": args.noise_percentile,
        "noise_sampled_points": sampled_points,
        "retained_ms1_points": retained_points,
        "mass_traces": standard_traces + high_recall_traces,
        "elution_peaks": standard_elution_peaks + high_recall_elution_peaks,
        "standard_pass_feature_rows": sum(source == "standard_pass" for _feature, source in feature_records),
        "high_recall_rescue_feature_rows": sum(source == "high_recall_rescue" for _feature, source in feature_records),
        "feature_rows": len(rows),
        "peak_shape_status_counts": {
            status: sum(row.get("peak_shape") == status for row in rows)
            for status in ("pass", "review", "fail", "not_evaluated")
        },
        "feature_csv": str(feature_csv),
        "feature_xml": str(feature_xml) if feature_map is not None else "",
        "parameters": {
            "mass_error_ppm": args.mass_error_ppm,
            "chrom_peak_snr": args.chrom_peak_snr,
            "high_recall_noise_percentile": args.high_recall_noise_percentile,
            "high_recall_noise_threshold_int": high_recall_threshold,
            "high_recall_chrom_peak_snr": args.high_recall_chrom_peak_snr,
            "high_recall_pass_enabled": not args.disable_high_recall_pass,
            "min_trace_length_seconds": args.min_trace_length_seconds,
            "chrom_fwhm_seconds": args.chrom_fwhm_seconds,
            "min_fwhm_seconds": args.min_fwhm_seconds,
            "max_fwhm_seconds": args.max_fwhm_seconds,
            "peak_shape_min_points": args.peak_shape_min_points,
            "peak_shape_min_snr": args.peak_shape_min_snr,
            "eic_mz_abs_tolerance": args.eic_mz_abs_tolerance,
        },
        "processing_order": [
            "MS1_mass_trace_detection",
            "elution_peak_detection",
            "metabolite_feature_assembly",
            "MS2_linking_required_next",
        ],
    }
    (args.out_dir / "openms_feature_detection_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if rows else 2


if __name__ == "__main__":
    raise SystemExit(main())
