#!/usr/bin/env python
"""Extract EIC/XIC peak images from mzML for visual peak review."""

from __future__ import annotations

import argparse
import base64
import bisect
import csv
import json
import math
import pickle
import struct
import statistics
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    for name in names:
        needle = name.lower()
        for low, key in lower.items():
            if needle in low and row.get(key):
                return row[key]
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() in {"", "-", "NA", "nan", "None"}:
            return None
        return float(str(value).strip().split()[0])
    except Exception:
        return None


def ppm_window(mz: float, ppm: float, abs_da: float) -> float:
    return max(abs_da, mz * ppm / 1_000_000.0)


def feature_id(row: dict[str, str], idx: int) -> str:
    return first(row, ["feature_id", "Feature ID", "Sample Feature ID", "peak_id", "Peak", "id"]) or f"F{idx + 1:05d}"


def feature_mz(row: dict[str, str]) -> float | None:
    return to_float(first(row, ["precursor_mz", "mz", "m/z", "MS (m/z)", "Observed precursor m/z", "Average Mz"]))


def feature_rt(row: dict[str, str]) -> float | None:
    return to_float(first(row, ["rt_min", "RT (min)", "RT", "retention time", "Average Rt(min)", "apex_rt"]))


def parse_mzml_ms1(mzml: Path) -> list[dict[str, Any]]:
    try:
        import pymzml

        scans: list[dict[str, Any]] = []
        run = pymzml.run.Reader(str(mzml))
        for spectrum in run:
            try:
                if int(spectrum.ms_level) != 1:
                    continue
                rt = spectrum.scan_time_in_minutes()
                peaks = spectrum.peaks("centroided")
                scans.append({"rt_min": float(rt), "peaks": peaks})
            except Exception:
                continue
        if scans:
            return scans
    except Exception:
        pass
    return parse_mzml_ms1_xml_fallback(mzml)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def cv_params(element: ET.Element) -> list[dict[str, str]]:
    params: list[dict[str, str]] = []
    for child in element.iter():
        if local_name(child.tag) == "cvParam":
            params.append(
                {
                    "accession": child.attrib.get("accession", ""),
                    "name": child.attrib.get("name", ""),
                    "value": child.attrib.get("value", ""),
                    "unitName": child.attrib.get("unitName", ""),
                    "unitAccession": child.attrib.get("unitAccession", ""),
                }
            )
    return params


def cv_value(element: ET.Element, accessions: set[str], names: set[str] | None = None) -> str:
    wanted_names = {name.lower() for name in names or set()}
    for param in cv_params(element):
        if param["accession"] in accessions or param["name"].lower() in wanted_names:
            return param["value"]
    return ""


def scan_time_minutes(spectrum: ET.Element) -> float | None:
    for child in spectrum.iter():
        if local_name(child.tag) != "cvParam":
            continue
        if child.attrib.get("accession") != "MS:1000016" and child.attrib.get("name", "").lower() != "scan start time":
            continue
        value = to_float(child.attrib.get("value"))
        if value is None:
            return None
        unit = child.attrib.get("unitName", "").lower()
        unit_acc = child.attrib.get("unitAccession", "")
        if "second" in unit or unit_acc == "UO:0000010":
            return value / 60.0
        return value
    return None


def decode_binary_data_array(array_element: ET.Element) -> tuple[str, list[float]]:
    array_type = ""
    precision = "64"
    compressed = False
    for param in cv_params(array_element):
        accession = param["accession"]
        name = param["name"].lower()
        if accession == "MS:1000514" or name == "m/z array":
            array_type = "mz"
        elif accession == "MS:1000515" or name == "intensity array":
            array_type = "intensity"
        elif accession == "MS:1000521" or "32-bit float" in name:
            precision = "32"
        elif accession == "MS:1000523" or "64-bit float" in name:
            precision = "64"
        elif accession == "MS:1000574" or "zlib compression" in name:
            compressed = True

    binary_text = ""
    for child in array_element:
        if local_name(child.tag) == "binary":
            binary_text = (child.text or "").strip()
            break
    if not array_type or not binary_text:
        return "", []

    raw = base64.b64decode(binary_text)
    if compressed:
        raw = zlib.decompress(raw)
    fmt_char = "f" if precision == "32" else "d"
    size = struct.calcsize("<" + fmt_char)
    usable_len = len(raw) - (len(raw) % size)
    if usable_len <= 0:
        return array_type, []
    count = usable_len // size
    values = list(struct.unpack("<" + fmt_char * count, raw[:usable_len]))
    return array_type, values


def parse_mzml_ms1_xml_fallback(mzml: Path) -> list[dict[str, Any]]:
    scans: list[dict[str, Any]] = []
    context = ET.iterparse(str(mzml), events=("end",))
    for _event, element in context:
        if local_name(element.tag) != "spectrum":
            continue
        try:
            ms_level_text = cv_value(element, {"MS:1000511"}, {"ms level"})
            if int(float(ms_level_text or "0")) != 1:
                element.clear()
                continue
            rt = scan_time_minutes(element)
            if rt is None:
                element.clear()
                continue
            mz_values: list[float] = []
            intensity_values: list[float] = []
            for child in element.iter():
                if local_name(child.tag) != "binaryDataArray":
                    continue
                array_type, values = decode_binary_data_array(child)
                if array_type == "mz":
                    mz_values = values
                elif array_type == "intensity":
                    intensity_values = values
            if mz_values and intensity_values:
                scans.append({"rt_min": float(rt), "peaks": list(zip(mz_values, intensity_values))})
        except Exception:
            pass
        finally:
            element.clear()
    return scans


def build_eic(scans: list[dict[str, Any]], mz: float, mz_tol: float, rt_center: float | None, rt_window: float) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    rt_min = None if rt_center is None else rt_center - rt_window
    rt_max = None if rt_center is None else rt_center + rt_window
    for scan in scans:
        rt = float(scan["rt_min"])
        if rt_min is not None and (rt < rt_min or rt > rt_max):
            continue
        intensity = 0.0
        for peak_mz, peak_intensity in scan["peaks"]:
            if abs(float(peak_mz) - mz) <= mz_tol:
                intensity += float(peak_intensity)
        out.append((rt, intensity))
    return sorted(out)


def index_ms1_scans(scans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexed: list[dict[str, Any]] = []
    for scan in scans:
        pairs: list[tuple[float, float]] = []
        for peak_mz, peak_intensity in scan.get("peaks", []):
            try:
                pairs.append((float(peak_mz), float(peak_intensity)))
            except Exception:
                continue
        pairs.sort(key=lambda item: item[0])
        indexed.append(
            {
                "rt_min": float(scan["rt_min"]),
                "mz_values": [item[0] for item in pairs],
                "intensity_values": [item[1] for item in pairs],
            }
        )
    return indexed


def default_ms1_index_cache(mzml: Path) -> Path:
    return mzml.with_name(f"{mzml.name}.plantms_ms1_index.pkl")


def load_or_build_ms1_index(mzml: Path, cache_path: Path | None = None) -> tuple[list[dict[str, Any]], str]:
    cache = cache_path or default_ms1_index_cache(mzml)
    mzml_stat = mzml.stat()
    if cache.exists():
        try:
            with cache.open("rb") as handle:
                payload = pickle.load(handle)
            if (
                payload.get("mzml") == str(mzml)
                and payload.get("mzml_size") == mzml_stat.st_size
                and payload.get("mzml_mtime") == mzml_stat.st_mtime
                and isinstance(payload.get("scans"), list)
            ):
                return payload["scans"], "cache_hit"
        except Exception:
            pass
    scans = index_ms1_scans(parse_mzml_ms1(mzml))
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("wb") as handle:
            pickle.dump(
                {
                    "mzml": str(mzml),
                    "mzml_size": mzml_stat.st_size,
                    "mzml_mtime": mzml_stat.st_mtime,
                    "scans": scans,
                },
                handle,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
    except Exception:
        return scans, "cache_write_failed"
    return scans, "cache_built"


def build_eic_indexed(
    scans: list[dict[str, Any]],
    mz: float,
    mz_tol: float,
    rt_center: float | None,
    rt_window: float,
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    rt_min = None if rt_center is None else rt_center - rt_window
    rt_max = None if rt_center is None else rt_center + rt_window
    mz_low = mz - mz_tol
    mz_high = mz + mz_tol
    for scan in scans:
        rt = float(scan["rt_min"])
        if rt_min is not None and (rt < rt_min or rt > rt_max):
            continue
        mz_values = scan.get("mz_values")
        intensity_values = scan.get("intensity_values")
        if mz_values is None or intensity_values is None:
            out.append(build_eic([scan], mz, mz_tol, rt, 0.0)[0])
            continue
        left = bisect.bisect_left(mz_values, mz_low)
        right = bisect.bisect_right(mz_values, mz_high)
        intensity = sum(float(value) for value in intensity_values[left:right])
        out.append((rt, intensity))
    return out


def peak_metrics(
    eic: list[tuple[float, float]],
    expected_rt: float | None,
    local_rt_window: float,
    apex_tolerance: float,
    max_peak_width: float,
) -> dict[str, Any]:
    def fmt(value: float | None, digits: int = 6) -> str:
        if value is None or not math.isfinite(value):
            return ""
        return f"{value:.{digits}g}"

    def robust_noise(points: list[tuple[float, float]], center_rt: float | None, exclude_window: float) -> tuple[float, float]:
        if not points:
            return 0.0, 0.0
        background = []
        for rt, intensity in points:
            if center_rt is not None and abs(rt - center_rt) <= exclude_window:
                continue
            background.append(max(0.0, float(intensity)))
        if len(background) < 5:
            background = [max(0.0, float(intensity)) for _, intensity in points]
        if not background:
            return 0.0, 0.0
        baseline = statistics.median(background)
        deviations = [abs(value - baseline) for value in background]
        mad = statistics.median(deviations) if deviations else 0.0
        p90 = sorted(background)[int(0.90 * (len(background) - 1))]
        noise = max(mad * 1.4826, p90 - baseline, 1.0)
        return baseline, noise

    if not eic:
        return {
            "eic_image_status": "no_image_points",
            "eic_status": "no_points",
            "local_peak_status": "no_points",
            "apex_rt_min": "",
            "apex_intensity": "",
            "local_apex_rt_min": "",
            "local_apex_intensity": "",
            "expected_rt_delta_min": "",
            "local_expected_rt_delta_min": "",
            "points_above_10pct": 0,
            "local_points_above_10pct": 0,
            "peak_width_10pct_min": "",
            "local_peak_width_10pct_min": "",
            "baseline_estimate": "",
            "noise_estimate": "",
            "local_signal_to_noise": "",
            "neighbor_dominance_ratio": "",
            "shape_flags": "no_eic_points",
        }
    apex_rt, apex_int = max(eic, key=lambda item: item[1])
    baseline, noise = robust_noise(eic, expected_rt, local_rt_window)
    flags: list[str] = []
    if apex_int <= 0:
        flags.append("no_signal")
    threshold = apex_int * 0.10
    above = [(rt, intensity) for rt, intensity in eic if intensity >= threshold and apex_int > 0]
    width = ""
    if above:
        width_value = max(rt for rt, _ in above) - min(rt for rt, _ in above)
        width = f"{width_value:.4f}"
        if width_value > max_peak_width:
            flags.append("broad_peak")
    else:
        flags.append("no_points_above_10pct")
    delta = ""
    if expected_rt is not None:
        delta_value = abs(apex_rt - expected_rt)
        delta = f"{delta_value:.4f}"
        if delta_value > apex_tolerance:
            flags.append("apex_rt_mismatch")

    local_points = eic
    if expected_rt is not None:
        local_points = [(rt, intensity) for rt, intensity in eic if abs(rt - expected_rt) <= local_rt_window]
    local_apex_rt = ""
    local_apex_int = ""
    local_delta = ""
    local_width = ""
    local_above_count = 0
    local_snr = ""
    neighbor_ratio = ""
    local_flags: list[str] = []
    if not local_points:
        local_flags.append("no_local_rt_points")
    else:
        local_rt, local_int = max(local_points, key=lambda item: item[1])
        local_apex_rt = f"{local_rt:.5f}"
        local_apex_int = f"{local_int:.6g}"
        local_signal = max(0.0, float(local_int) - baseline)
        snr_value = local_signal / noise if noise > 0 else 0.0
        local_snr = f"{snr_value:.3f}"
        dominance_value = float(apex_int) / max(float(local_int), 1.0)
        neighbor_ratio = f"{dominance_value:.3f}"
        if local_int <= 0:
            local_flags.append("no_local_signal")
        if snr_value < 3:
            local_flags.append("flat_or_noise_only")
        elif snr_value < 10:
            local_flags.append("low_snr_review")
        local_threshold = local_int * 0.10
        local_above = [(rt, intensity) for rt, intensity in local_points if intensity >= local_threshold and local_int > 0]
        local_above_count = len(local_above)
        if local_above:
            local_width_value = max(rt for rt, _ in local_above) - min(rt for rt, _ in local_above)
            local_width = f"{local_width_value:.4f}"
            if local_width_value > max_peak_width:
                local_flags.append("local_broad_peak")
        else:
            local_flags.append("no_local_points_above_10pct")
        if expected_rt is not None:
            local_delta_value = abs(local_rt - expected_rt)
            local_delta = f"{local_delta_value:.4f}"
            if local_delta_value > apex_tolerance:
                local_flags.append("local_apex_rt_mismatch")
        if local_above_count < 3 and local_int > 0:
            local_flags.append("too_few_local_peak_points")
        if expected_rt is not None and abs(apex_rt - expected_rt) > apex_tolerance and dominance_value >= 2.0:
            local_flags.append("neighbor_or_coeluting_peak_dominates_window")

    if len(above) < 3 and apex_int > 0:
        flags.append("too_few_peak_points")
    local_peak_status = "local_peak_pass" if not local_flags else "local_peak_review"
    if "apex_rt_mismatch" in flags and local_peak_status == "local_peak_pass":
        flags.append("neighbor_or_coeluting_peak_dominates_window")
    return {
        "eic_image_status": "image_written",
        "eic_status": "review" if flags else "eic_extracted",
        "local_peak_status": local_peak_status,
        "apex_rt_min": f"{apex_rt:.5f}",
        "apex_intensity": f"{apex_int:.6g}",
        "local_apex_rt_min": local_apex_rt,
        "local_apex_intensity": local_apex_int,
        "expected_rt_delta_min": delta,
        "local_expected_rt_delta_min": local_delta,
        "points_above_10pct": len(above),
        "local_points_above_10pct": local_above_count,
        "peak_width_10pct_min": width,
        "local_peak_width_10pct_min": local_width,
        "baseline_estimate": fmt(baseline),
        "noise_estimate": fmt(noise),
        "local_signal_to_noise": local_snr,
        "neighbor_dominance_ratio": neighbor_ratio,
        "shape_flags": ";".join(flags),
        "local_shape_flags": ";".join(local_flags),
    }


def plot_eic(eic: list[tuple[float, float]], mz: float, expected_rt: float | None, out_png: Path, title: str) -> None:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image, ImageDraw

    width, height = 760, 300
    left, top, right, bottom = 62, 38, width - 28, height - 48
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([left, top, right, bottom], outline=(180, 190, 200), width=1)
    draw.text((left, 15), title[:140], fill=(20, 30, 45))
    draw.text((left, height - 32), f"EIC m/z {mz:.5f}; renderer=PIL-fast", fill=(50, 60, 75))
    if not eic:
        draw.text((left + 20, top + 20), "No EIC points", fill=(180, 30, 30))
        img.save(out_png)
        return
    rt_values = [x for x, _ in eic]
    intensity_values = [max(0.0, y) for _, y in eic]
    rt_min, rt_max = min(rt_values), max(rt_values)
    int_max = max(intensity_values) or 1.0

    def x_map(rt: float) -> int:
        if rt_max == rt_min:
            return (left + right) // 2
        return int(left + (rt - rt_min) / (rt_max - rt_min) * (right - left))

    def y_map(intensity: float) -> int:
        return int(bottom - max(0.0, intensity) / int_max * (bottom - top))

    points = [(x_map(rt), y_map(intensity)) for rt, intensity in eic]
    if len(points) == 1:
        x, y = points[0]
        draw.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(31, 119, 180))
    else:
        draw.line(points, fill=(31, 119, 180), width=2)
    if expected_rt is not None and rt_min <= expected_rt <= rt_max:
        x = x_map(expected_rt)
        draw.line([x, top, x, bottom], fill=(214, 39, 40), width=2)
        draw.text((x + 4, top + 8), "expected RT", fill=(214, 39, 40))
    draw.text((left, bottom + 10), f"RT {rt_min:.3f}-{rt_max:.3f} min", fill=(50, 60, 75))
    draw.text((right - 220, bottom + 10), f"max intensity {int_max:.3g}", fill=(50, 60, 75))
    img.save(out_png)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract EIC peak images from mzML for feature/candidate rows.")
    parser.add_argument("--mzml", required=True, type=Path)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--ppm-tolerance", type=float, default=10.0)
    parser.add_argument("--rt-window-min", type=float, default=1.0)
    parser.add_argument("--local-rt-window-min", type=float, default=0.15)
    parser.add_argument("--apex-tolerance-min", type=float, default=0.20)
    parser.add_argument("--max-peak-width-min", type=float, default=1.50)
    parser.add_argument("--max-features", type=int, default=200)
    parser.add_argument(
        "--max-images",
        type=int,
        default=200,
        help="Render at most this many PNG files while still calculating EIC metrics for every selected feature.",
    )
    parser.add_argument("--ms1-index-cache", type=Path, help="Reusable pickle cache for parsed/indexed MS1 scans.")
    args = parser.parse_args()

    rows = read_csv(args.features)
    if args.max_features > 0:
        rows = rows[: args.max_features]
    scans, cache_status = load_or_build_ms1_index(args.mzml, args.ms1_index_cache)
    image_dir = args.out_dir / "eic_images"
    audit_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        fid = feature_id(row, idx)
        mz = feature_mz(row)
        rt = feature_rt(row)
        if mz is None:
            audit_rows.append({"feature_id": fid, "eic_status": "missing_mz", "shape_flags": "missing_mz"})
            continue
        mz_tol = ppm_window(mz, args.ppm_tolerance, args.mz_abs_tolerance)
        eic = build_eic_indexed(scans, mz, mz_tol, rt, args.rt_window_min)
        safe_fid = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in fid)
        render_image = args.max_images < 0 or idx < args.max_images
        png = image_dir / f"{idx + 1:04d}_{safe_fid}_mz{mz:.4f}.png"
        if render_image:
            plot_eic(eic, mz, rt, png, f"{fid} RT {rt if rt is not None else 'NA'}")
        metrics = peak_metrics(eic, rt, args.local_rt_window_min, args.apex_tolerance_min, args.max_peak_width_min)
        metrics["eic_image_status"] = "image_written" if render_image else "not_rendered_bounded"
        out = {
            "feature_id": fid,
            "mz": f"{mz:.6f}",
            "expected_rt_min": "" if rt is None else f"{rt:.5f}",
            "mz_tolerance_da": f"{mz_tol:.6f}",
            "eic_image": str(png) if render_image else "",
            **metrics,
        }
        audit_rows.append(out)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "eic_peak_image_audit.csv", audit_rows)
    summary = {
        "mzml": str(args.mzml),
        "features": str(args.features),
        "ms1_scans": len(scans),
        "ms1_index_cache_status": cache_status,
        "ms1_index_cache": str(args.ms1_index_cache or default_ms1_index_cache(args.mzml)),
        "features_processed": len(audit_rows),
        "max_images": args.max_images,
        "images_written": sum(1 for row in audit_rows if row.get("eic_image_status") == "image_written"),
        "images_dir": str(image_dir),
        "status_counts": dict(CounterLike(row["eic_status"] for row in audit_rows)),
        "image_status_counts": dict(CounterLike(row.get("eic_image_status", "") for row in audit_rows)),
        "local_peak_status_counts": dict(CounterLike(row.get("local_peak_status", "") for row in audit_rows)),
    }
    (args.out_dir / "eic_peak_image_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


class CounterLike(dict):
    def __init__(self, values: Any) -> None:
        super().__init__()
        for value in values:
            self[value] = self.get(value, 0) + 1


if __name__ == "__main__":
    raise SystemExit(main())
