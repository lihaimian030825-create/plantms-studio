#!/usr/bin/env python
"""Link chromatographic feature-table rows to MGF MS2 spectra by RT and m/z."""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return None
        parsed = float(str(value).strip().split()[0])
        return parsed if math.isfinite(parsed) else None
    except Exception:
        return None


def ppm_delta(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def within_mz_tolerance(observed: float, expected: float, ppm_tolerance: float, abs_tolerance: float) -> bool:
    ppm_window = expected * ppm_tolerance / 1_000_000.0
    return abs(observed - expected) <= max(abs_tolerance, ppm_window)


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key is not None:
            return row.get(key, "")
    # Known aliases only. Substring guessing turns rt_start_min into an apex RT
    # ('rt_min' also occurs at the end of 'start_min') and source IDs into features.
    return ""


def read_feature_table(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def parse_mgf(path: Path) -> list[dict[str, Any]]:
    spectra: list[dict[str, Any]] = []
    meta: dict[str, str] = {}
    peaks: list[tuple[float, float]] = []
    in_block = False

    def finish() -> None:
        precursor = to_float(meta.get("PEPMASS"))
        rt_seconds = to_float(meta.get("RTINSECONDS") or meta.get("RTINSECONDS[0]"))
        title = meta.get("TITLE", "")
        scan = meta.get("SCANS", "")
        if precursor is None or precursor <= 0:
            return
        ranked_peaks = sorted(peaks, key=lambda item: item[1], reverse=True)
        isolation_target = to_float(meta.get("ISOLATIONWINDOWTARGETMZ"))
        isolation_lower = to_float(meta.get("ISOLATIONWINDOWLOWEROFFSET"))
        isolation_upper = to_float(meta.get("ISOLATIONWINDOWUPPEROFFSET"))
        mode = str(meta.get('IONMODE') or meta.get('POLARITY') or '').strip().upper()
        charge = str(meta.get('CHARGE') or '').strip()
        signs = set(re.findall(r'[+-]', charge))
        declared = 'POS' if mode in {'POS','POSITIVE','+'} else 'NEG' if mode in {'NEG','NEGATIVE','-'} else ''
        charge_mode = 'POS' if signs == {'+'} else 'NEG' if signs == {'-'} else ''
        conflict = bool(declared and charge_mode and declared != charge_mode) or len(signs) > 1
        spectra.append(
            {
                "title": title,
                "scan": scan,
                "precursor_mz": precursor,
                "polarity": declared or charge_mode,
                "polarity_conflict": conflict,
                "charge": charge,
                "adduct": meta.get('ADDUCT', meta.get('PRECURSORTYPE', '')),
                "collision_energy": meta.get('COLLISIONENERGY', meta.get('CE', '')),
                "rt_min": None if rt_seconds is None else rt_seconds / 60.0,
                "fragment_count": len(peaks),
                "peaks": peaks,
                # The top-50 field is a display preview, never the matching input.
                "all_ms2_fragments": "; ".join(
                    f"{mz:.8f}:{intensity:.8g}" for mz, intensity in peaks
                ),
                "precursor_intensity": to_float(meta.get("PRECURSORINTENSITY")),
                "isolation_target_mz": isolation_target,
                "isolation_lower_offset": isolation_lower,
                "isolation_upper_offset": isolation_upper,
                "top_ms2_fragments": "; ".join(
                    f"{mz:.6f}:{intensity:.6g}" for mz, intensity in ranked_peaks[:50]
                ),
            }
        )

    with path.open(encoding="utf-8-sig", errors="ignore") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            upper = line.upper()
            if upper == "BEGIN IONS":
                if in_block:
                    raise ValueError('nested_or_truncated_mgf_block')
                in_block = True
                meta = {}
                peaks = []
                continue
            if upper == "END IONS":
                if in_block:
                    finish()
                in_block = False
                continue
            if not in_block:
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                meta[key.strip().upper()] = value.strip()
                continue
            parts = re.split(r"\s+", line)
            if len(parts) >= 2:
                mz, intensity = to_float(parts[0]), to_float(parts[1])
                if mz is not None and mz > 0 and intensity is not None and intensity > 0:
                    peaks.append((mz, intensity))
    if in_block:
        raise ValueError('truncated_mgf_block')
    return sorted(spectra, key=lambda item: float(item["precursor_mz"]))


def spectrum_cosine(
    left: list[tuple[float, float]],
    right: list[tuple[float, float]],
    tolerance_da: float = 0.05,
) -> float:
    if not left or not right:
        return 0.0
    left_ranked = sorted(left, key=lambda item: item[0])
    right_ranked = sorted(right, key=lambda item: item[0])
    right_masses = [item[0] for item in right_ranked]
    left_norm = math.sqrt(sum(max(intensity, 0.0) for _mz, intensity in left_ranked))
    right_norm = math.sqrt(sum(max(intensity, 0.0) for _mz, intensity in right_ranked))
    if left_norm <= 0 or right_norm <= 0:
        return 0.0
    used: set[int] = set()
    dot = 0.0
    for mz, intensity in left_ranked:
        best_index = -1
        best_delta = tolerance_da + 1.0
        lower = bisect.bisect_left(right_masses, math.nextafter(mz - tolerance_da, -math.inf))
        upper = bisect.bisect_right(right_masses, math.nextafter(mz + tolerance_da, math.inf))
        for idx in range(lower, upper):
            if idx in used:
                continue
            other_mz = right_ranked[idx][0]
            delta = abs(mz - other_mz)
            if delta <= tolerance_da and delta < best_delta:
                best_index = idx
                best_delta = delta
        if best_index >= 0:
            used.add(best_index)
            dot += math.sqrt(max(intensity, 0.0)) * math.sqrt(max(right_ranked[best_index][1], 0.0))
    return dot / (left_norm * right_norm)


def isolation_window_status(spectrum: dict[str, Any], feature_mz: float | None) -> tuple[str, float | None]:
    if feature_mz is None:
        return "feature_mz_missing", None
    target = spectrum.get("isolation_target_mz")
    lower = spectrum.get("isolation_lower_offset")
    upper = spectrum.get("isolation_upper_offset")
    if target is None or lower is None or upper is None:
        return "metadata_missing", None
    low = float(target) - float(lower)
    high = float(target) + float(upper)
    return ("covers_feature" if low <= feature_mz <= high else "excludes_feature"), high - low


def best_matches(
    feature_mz: float | None,
    feature_rt: float | None,
    rt_start: float | None,
    rt_end: float | None,
    spectra: list[dict[str, Any]],
    ppm_tolerance: float,
    abs_tolerance: float,
    rt_tolerance_min: float,
    precursor_index: list[float] | None = None,
) -> list[dict[str, Any]]:
    if feature_mz is None:
        return []
    hits: list[dict[str, Any]] = []
    mz_window = max(abs_tolerance, feature_mz * ppm_tolerance / 1_000_000.0)
    if precursor_index is None:
        candidates = spectra
    else:
        left = bisect.bisect_left(precursor_index, math.nextafter(feature_mz - mz_window, -math.inf))
        right = bisect.bisect_right(precursor_index, math.nextafter(feature_mz + mz_window, math.inf))
        candidates = spectra[left:right]
    for spectrum in candidates:
        mz_da = float(spectrum["precursor_mz"]) - feature_mz
        mz_ppm = ppm_delta(float(spectrum["precursor_mz"]), feature_mz)
        if not within_mz_tolerance(float(spectrum["precursor_mz"]), feature_mz, ppm_tolerance, abs_tolerance):
            continue
        rt = spectrum.get("rt_min")
        rt_delta = None
        position = "missing_ms2_rt_or_feature_rt"
        if feature_rt is not None and rt is not None:
            rt_delta = abs(float(rt) - feature_rt)
            position = classify_ms2_position(feature_rt, rt_start, rt_end, float(rt), rt_tolerance_min)
            if position == "off_peak":
                continue
        hits.append({**spectrum, "mz_error_da": mz_da, "mz_error_ppm": mz_ppm, "rt_delta_min": rt_delta, "ms2_position_in_peak": position})
    return sorted(hits, key=lambda item: (999 if item["rt_delta_min"] is None else item["rt_delta_min"], abs(item["mz_error_ppm"])))


def classify_ms2_position(
    feature_rt: float,
    rt_start: float | None,
    rt_end: float | None,
    ms2_rt: float,
    apex_tolerance_min: float,
) -> str:
    # A broad apex tolerance cannot override measured chromatographic boundaries.
    if rt_start is not None and rt_end is not None and rt_end >= rt_start:
        if not rt_start <= ms2_rt <= rt_end:
            return "off_peak"
    delta = abs(ms2_rt - feature_rt)
    if delta <= apex_tolerance_min:
        return "near_apex"
    if rt_start is not None and rt_end is not None and rt_end >= rt_start:
        if rt_start <= ms2_rt <= rt_end:
            width = max(rt_end - rt_start, 1e-9)
            left = rt_start + 0.20 * width
            right = rt_end - 0.20 * width
            if left <= ms2_rt <= right:
                return "inside_peak_not_apex"
            return "edge"
        return "off_peak"
    return "off_peak"


def audit_row(
    row: dict[str, str],
    idx: int,
    spectra: list[dict[str, Any]],
    precursor_index: list[float],
    args: argparse.Namespace,
) -> dict[str, str]:
    feature_id = first(row, ["feature_id", "Feature ID", "peak_id", "Peak ID", "Alignment ID", "id"]) or f"F{idx + 1:05d}"
    rt = to_float(
        first(
            row,
            [
                "rt_min",
                "RT",
                "retention time",
                "Average Rt(min)",
                "average_rt",
                "feature_rt",
                "apex_rt",
                "rt_apex_min",
            ],
        )
    )
    rt_start = to_float(first(row, ["rt_start_min", "rt_start", "start_rt", "RT start", "left_rt"]))
    rt_end = to_float(first(row, ["rt_end_min", "rt_end", "end_rt", "RT end", "right_rt"]))
    mz = to_float(first(row, ["mz", "m/z", "precursor_mz", "Average Mz", "average_mz", "feature_mz"]))
    matches = best_matches(
        mz,
        rt,
        rt_start,
        rt_end,
        spectra,
        args.ppm_tolerance,
        args.mz_abs_tolerance,
        args.rt_tolerance_min,
        precursor_index,
    )

    flags: list[str] = []
    if rt is None:
        flags.append("missing_feature_rt")
    if rt_start is None or rt_end is None:
        flags.append("missing_feature_rt_boundary")
    if mz is None:
        flags.append("missing_feature_mz")
    replicate_min_cosine: float | None = None
    if not matches:
        flags.append("no_mgf_ms2_match_by_rt_mz")
        status = "no_ms2_link"
        best = None
    elif len(matches) > 1:
        flags.append("multiple_mgf_ms2_matches")
        best = matches[0]
        near_apex_matches = [m for m in matches if m.get("ms2_position_in_peak") == "near_apex"]
        replicate_scores = [
            spectrum_cosine(best.get("peaks", []), candidate.get("peaks", []))
            for candidate in near_apex_matches
            if candidate is not best and (
                not best.get('collision_energy') or not candidate.get('collision_energy')
                or str(best['collision_energy']).strip() == str(candidate['collision_energy']).strip())
        ]
        replicate_min_cosine = min(replicate_scores) if replicate_scores else None
        if replicate_min_cosine is not None and replicate_min_cosine < args.min_replicate_cosine:
            flags.append("incompatible_near_apex_ms2_scans")
            status = "ambiguous_ms2_link"
        elif best.get("ms2_position_in_peak") == "near_apex" and near_apex_matches:
            # Multiple DDA MS2 scans can be acquired on the same chromatographic feature.
            # Treat this as a strict feature/MS2 link when the best scan is near apex;
            # downstream name/isomer gates still handle conflicting annotations.
            flags.append("multiple_near_apex_mgf_ms2_replicates")
            status = "linked_ms2"
        else:
            status = "ambiguous_ms2_link"
    elif matches[0].get("ms2_position_in_peak") in {"edge", "inside_peak_not_apex"}:
        flags.append(f"ms2_position_{matches[0].get('ms2_position_in_peak')}")
        status = "weak_ms2_link"
        best = matches[0]
    elif matches[0].get("ms2_position_in_peak") == "missing_ms2_rt_or_feature_rt":
        flags.append("missing_ms2_rt_or_feature_rt")
        status = "weak_ms2_link"
        best = matches[0]
    else:
        status = "linked_ms2"
        best = matches[0]
    if best and best.get("ms2_position_in_peak") == "missing_ms2_rt_or_feature_rt":
        if "missing_ms2_rt_or_feature_rt" not in flags:
            flags.append("missing_ms2_rt_or_feature_rt")
    if best and int(best.get("fragment_count") or 0) < args.min_fragments:
        flags.append("matched_ms2_too_few_fragments")
        if status != "ambiguous_ms2_link":
            status = "weak_ms2_link"
    if best and best.get('polarity_conflict'):
        flags.append('contradictory_ms2_polarity_metadata')
        status = 'ambiguous_ms2_link'
    if best and getattr(args, 'sample_polarity', '') and best.get('polarity') and best['polarity'] != args.sample_polarity:
        flags.append('ms2_polarity_conflicts_with_requested_sample')
        status = 'ambiguous_ms2_link'
    if best and not best.get('collision_energy'):
        flags.append('collision_energy_unreported')
    isolation_status, isolation_width = isolation_window_status(best or {}, mz)
    if best and isolation_status == "metadata_missing":
        flags.append("isolation_window_metadata_missing")
    elif best and isolation_status == "excludes_feature":
        flags.append("isolation_window_excludes_feature")
        status = "ambiguous_ms2_link"

    out = dict(row)
    out.update(
        {
            "feature_id": feature_id,
            # Round-trip values for downstream tolerance decisions; display
            # rounding must not turn an out-of-window mass into a passing hit.
            "feature_mz": "" if mz is None else repr(mz),
            "feature_rt": "" if rt is None else f"{rt:.5f}",
            "feature_rt_apex_min": "" if rt is None else f"{rt:.5f}",
            "feature_rt_start_min": "" if rt_start is None else f"{rt_start:.5f}",
            "feature_rt_end_min": "" if rt_end is None else f"{rt_end:.5f}",
            "feature_id_audit": feature_id,
            "mgf_link_status": status,
            "mgf_link_flags": ";".join(flags),
            "linked_mgf_title": "" if not best else str(best.get("title", "")),
            "linked_mgf_scan": "" if not best else str(best.get("scan", "")),
            "ms2_scan_id": "" if not best else str(best.get("scan", "") or best.get("title", "")),
            "linked_mgf_precursor_mz": "" if not best else repr(float(best['precursor_mz'])),
            "ms2_precursor_mz": "" if not best else repr(float(best['precursor_mz'])),
            "polarity": (best.get('polarity') if best else '') or first(row, ['polarity','ion_mode']),
            "adduct": (best.get('adduct') if best else '') or first(row, ['adduct']),
            "ms2_charge": '' if not best else best.get('charge',''),
            "ms2_collision_energy": '' if not best else best.get('collision_energy',''),
            "linked_mgf_rt_min": "" if not best or best.get("rt_min") is None else f"{float(best['rt_min']):.5f}",
            "ms2_rt_min": "" if not best or best.get("rt_min") is None else f"{float(best['rt_min']):.5f}",
            "linked_mgf_mz_error_ppm": "" if not best else f"{float(best['mz_error_ppm']):.3f}",
            "delta_mz_ppm": "" if not best else f"{float(best['mz_error_ppm']):.3f}",
            "linked_mgf_mz_error_da": "" if not best else f"{float(best['mz_error_da']):.6f}",
            "linked_mgf_rt_delta_min": ""
            if not best or best.get("rt_delta_min") is None
            else f"{float(best['rt_delta_min']):.5f}",
            "delta_rt_to_apex_min": ""
            if not best or best.get("rt_delta_min") is None
            else f"{float(best['rt_delta_min']):.5f}",
            "ms2_position_in_peak": "" if not best else str(best.get("ms2_position_in_peak", "")),
            "linked_mgf_fragment_count": "" if not best else str(best.get("fragment_count", "")),
            "ms2_precursor_intensity": "" if not best or best.get("precursor_intensity") is None else f"{float(best['precursor_intensity']):.6g}",
            "isolation_window_status": isolation_status if best else "",
            "isolation_window_width_da": "" if isolation_width is None else f"{isolation_width:.6f}",
            "replicate_ms2_min_cosine": "" if replicate_min_cosine is None else f"{replicate_min_cosine:.4f}",
            "candidate_mgf_match_count": str(len(matches)),
            "top_ms2_fragments": "" if not best else str(best.get("top_ms2_fragments", "")),
            "all_ms2_fragments": "" if not best else str(best.get("all_ms2_fragments", "; ".join(
                f"{mass:.8f}:{intensity:.8g}" for mass, intensity in best.get("peaks", [])
            ))),
            "peak_shape": first(row, ["peak_shape", "feature_peak_shape"]),
            "ms1_ms2_aligned": "yes" if best and status == "linked_ms2" else "unclear",
            "ms2_near_apex": "yes"
            if best and best.get("ms2_position_in_peak") == "near_apex"
            else "unclear",
        }
    )
    return out


def mark_shared_scan_ambiguity(rows: list[dict[str, str]]) -> int:
    by_scan: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        scan = str(row.get("ms2_scan_id") or "").strip()
        if scan:
            by_scan.setdefault(scan, []).append(row)
    conflicts = 0
    for linked_rows in by_scan.values():
        feature_ids = {str(row.get("feature_id") or "") for row in linked_rows}
        if len(feature_ids) <= 1:
            continue
        conflicts += 1
        for row in linked_rows:
            flags = [value for value in str(row.get("mgf_link_flags") or "").split(";") if value]
            if "same_ms2_scan_linked_to_multiple_features" not in flags:
                flags.append("same_ms2_scan_linked_to_multiple_features")
            row["mgf_link_flags"] = ";".join(flags)
            row["mgf_link_status"] = "ambiguous_ms2_link"
            row["ms1_ms2_aligned"] = "unclear"
    return conflicts


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    seen_fields: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen_fields:
                fields.append(key)
                seen_fields.add(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Link feature-table rows to MGF MS2 spectra by precursor m/z and RT.")
    parser.add_argument("--feature-table", required=True, type=Path)
    parser.add_argument("--mgf", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm-tolerance", type=float, default=10.0)
    parser.add_argument("--mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    parser.add_argument("--min-fragments", type=int, default=3)
    parser.add_argument("--min-replicate-cosine", type=float, default=0.60)
    parser.add_argument('--sample-polarity', choices=['POS','NEG'], default='')
    parser.add_argument('--mzml-metadata',type=Path)
    args = parser.parse_args()

    rows = read_feature_table(args.feature_table)
    spectra = parse_mgf(args.mgf)
    if args.mzml_metadata:
        from ms_data_validation import digest
        metadata=json.loads(args.mzml_metadata.read_text(encoding='utf-8'))
        if digest(args.mgf)!=metadata['mgf_sha256']:raise ValueError('mgf_changed_since_metadata_validation')
        for spectrum in spectra:
            real=metadata['ms2'].get(spectrum['title']) or metadata['ms2'].get(spectrum['scan'])
            if real is None:raise ValueError('unbound_ms2_metadata')
            if spectrum.get('polarity') and spectrum['polarity']!=real['polarity']:raise ValueError('mgf_mzml_polarity_conflict')
            spectrum['polarity']=real['polarity']
            spectrum['charge']=real.get('precursor_charge','') or spectrum['charge']
            spectrum['collision_energy']=real.get('collision_energy','') or spectrum['collision_energy']
            for key in ['isolation_target_mz','isolation_lower_offset','isolation_upper_offset']:
                value=to_float(real.get(key))
                if value is not None:spectrum[key]=value
    precursor_index = [float(spectrum["precursor_mz"]) for spectrum in spectra]
    audited = [audit_row(row, idx, spectra, precursor_index, args) for idx, row in enumerate(rows)]
    shared_scan_conflicts = mark_shared_scan_ambiguity(audited)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "feature_mgf_ms2_link_audit.csv", audited)
    summary = {
        "feature_table": str(args.feature_table),
        "mgf": str(args.mgf),
        "features": len(audited),
        "mgf_spectra": len(spectra),
        "status_counts": dict(Counter(row["mgf_link_status"] for row in audited)),
        "flag_counts": dict(Counter(flag for row in audited for flag in row["mgf_link_flags"].split(";") if flag)),
        "ppm_tolerance": args.ppm_tolerance,
        "mz_abs_tolerance": args.mz_abs_tolerance,
        "rt_tolerance_min": args.rt_tolerance_min,
        "min_fragments": args.min_fragments,
        "min_replicate_cosine": args.min_replicate_cosine,
        "shared_scan_conflict_count": shared_scan_conflicts,
        "peakview_inspired_rule": "MS2 must fall inside the selected feature RT boundary; isolation and repeated-scan conflicts remain explicit.",
    }
    (args.out_dir / "feature_mgf_ms2_link_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
