#!/usr/bin/env python3
"""Build a fresh feature-first LC-MS/MS screening pool from MS-DIAL MSP output.

This script is intentionally independent of any previous candidate-name table.
It starts from feature spectra, applies broad route-priority diagnostic rules,
and writes explicit count layers so a high-recall pool is not confused with a
strict or paper-ready table.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path


DEFAULT_POS_TARGETS = [
    ("Delphinidin-3-glucoside", 465.10315, "303.0500"),
    ("Cyanidin-3-glucoside", 449.10824, "287.0550"),
    ("Petunidin-3-glucoside", 479.11880, "317.0660"),
    ("Peonidin-3-glucoside", 463.12389, "301.0710"),
    ("Pelargonidin-3-glucoside", 433.11332, "271.0610"),
    ("Delphinidin-3-rutinoside / Cyanidin-3-sophoroside isomer", 611.16070, "303.0500;287.0550;449.1080;465.1030"),
    ("Cyanidin rutinoside/coumaroylhexoside isomer", 595.16575, "287.0550;433.1130"),
    ("Peonidin-3-rutinoside", 609.18140, "301.0710;447.1290"),
    ("Pelargonidin-3-rutinoside", 579.17090, "271.0610;433.1130"),
    ("Petunidin-3-rutinoside", 625.17630, "317.0660;463.1240"),
    ("Cyanidin-3-glucosylrutinoside", 757.21920, "287.0550;449.1080;595.1658"),
]

DEFAULT_DIAGNOSTIC_FRAGMENTS = [271.0610, 287.0550, 301.0710, 303.0500, 317.0660, 331.0810]
DEFAULT_NEUTRAL_LOSSES = [146.0579, 162.0528, 294.0951, 308.1107, 324.1056]


def ppm(observed: float, theoretical: float) -> float:
    return (observed - theoretical) / theoretical * 1_000_000.0


def parse_float_list(value: str) -> list[float]:
    if not value:
        return []
    return [float(part.strip()) for part in re.split(r"[;,]", value) if part.strip()]


def parse_targets(path: Path | None) -> list[tuple[str, float, list[float]]]:
    if path is None:
        return [(name, mz, parse_float_list(frags)) for name, mz, frags in DEFAULT_POS_TARGETS]
    rows: list[tuple[str, float, list[float]]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = (
                row.get("name")
                or row.get("annotation")
                or row.get("target_name")
                or row.get("compound")
                or row.get("compound_or_family")
                or row.get("reference_name")
                or row.get("paper_compound")
                or row.get("conservative_name")
                or row.get("possible_exact_name")
            )
            mz = (
                row.get("mz")
                or row.get("target_mz")
                or row.get("precursor_mz")
                or row.get("target_precursor_mz")
                or row.get("expected_mz")
                or row.get("reference_observed_mz")
            )
            fragments = (
                row.get("diagnostic_fragments")
                or row.get("target_diagnostic_fragments")
                or row.get("expected_fragments")
                or row.get("fragments")
                or row.get("diagnostic_ms2")
                or ""
            )
            if not name or not mz:
                continue
            rows.append((name, float(mz), parse_float_list(fragments)))
    return rows


def parse_msdial_msp(path: Path) -> list[dict]:
    entries: list[dict] = []
    current: dict | None = None
    in_peaks = False
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                if current is not None:
                    entries.append(current)
                    current = None
                in_peaks = False
                continue
            if line.startswith("NAME:"):
                if current is not None:
                    entries.append(current)
                current = {"name": line.split(":", 1)[1].strip(), "peaks": []}
                in_peaks = False
                continue
            if current is None:
                continue
            if line.startswith("PRECURSORMZ:"):
                current["precursor_mz"] = float(line.split(":", 1)[1].strip())
            elif line.startswith("PRECURSORTYPE:"):
                current["adduct"] = line.split(":", 1)[1].strip()
            elif line.startswith("IONMODE:"):
                current["ion_mode"] = line.split(":", 1)[1].strip()
            elif line.startswith("RETENTIONTIME:"):
                current["rt_min"] = float(line.split(":", 1)[1].strip())
            elif line.startswith("COMMENT:"):
                comment = line.split(":", 1)[1].strip()
                current["comment"] = comment
                for key, out_key in [
                    ("PEAKID", "feature_id"),
                    ("PEAKHEIGHT", "height"),
                    ("PEAKAREA", "area"),
                    ("MS1SCAN", "ms1_scan"),
                    ("MS2SCAN", "ms2_scan"),
                ]:
                    match = re.search(rf"{key}=([^|]+)", comment)
                    if match:
                        value = match.group(1)
                        if key == "PEAKID":
                            # Preserve IDs emitted by the accepted feature-table route so
                            # fresh screening rows remain traceable into the linkage audit.
                            current[out_key] = value if value.startswith(("OPENMS_", "MSDIAL_")) else f"MSDIAL_{value}"
                        else:
                            current[out_key] = value
            elif line.startswith("Num Peaks:"):
                current["num_peaks_declared"] = int(line.split(":", 1)[1].strip())
                in_peaks = True
            elif in_peaks:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        current["peaks"].append((float(parts[0]), float(parts[1])))
                    except ValueError:
                        pass
    if current is not None:
        entries.append(current)
    return entries


def nearest_hits(values: list[float], targets: list[float], tolerance: float) -> list[str]:
    hits: list[str] = []
    for value in values:
        for target in targets:
            if abs(value - target) <= tolerance:
                hits.append(f"{value:.4f}")
    return sorted(set(hits))


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a fresh feature-first high-recall screening pool from MS-DIAL .mdmsp/.msp.")
    parser.add_argument("--mdmsp", required=True, help="MS-DIAL .mdmsp/.msp feature spectra export.")
    parser.add_argument("--out-dir", required=True, help="Output directory.")
    parser.add_argument("--targets", help="Optional CSV with name,target_mz,diagnostic_fragments columns.")
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.06)
    parser.add_argument("--neutral-loss-tolerance-da", type=float, default=0.25)
    parser.add_argument("--min-ms2-peaks", type=int, default=3)
    args = parser.parse_args()

    mdmsp = Path(args.mdmsp)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    targets = parse_targets(Path(args.targets) if args.targets else None)
    entries = parse_msdial_msp(mdmsp)
    rows: list[dict] = []

    for entry in entries:
        precursor = entry.get("precursor_mz")
        if precursor is None:
            continue
        positive_peaks = [(mz, intensity) for mz, intensity in entry.get("peaks", []) if intensity > 0]
        if len(positive_peaks) < args.min_ms2_peaks:
            continue
        fragment_mzs = [mz for mz, _ in positive_peaks]

        annotations: list[str] = []
        evidence: list[str] = []
        target_hit_count = 0
        expected_fragment_hit_count = 0

        for name, target_mz, expected_fragments in targets:
            error_ppm = ppm(precursor, target_mz)
            if abs(error_ppm) > args.ppm:
                continue
            target_hit_count += 1
            expected_hits = nearest_hits(fragment_mzs, expected_fragments, args.fragment_tolerance_da)
            annotations.append(name)
            evidence.append(f"target_mz_10ppm:{name}:{error_ppm:.2f}ppm")
            if expected_hits:
                expected_fragment_hit_count += len(expected_hits)
                evidence.append("expected_fragment:" + ",".join(expected_hits[:5]))

        diagnostic_hits = nearest_hits(fragment_mzs, DEFAULT_DIAGNOSTIC_FRAGMENTS, args.fragment_tolerance_da)
        loss_hits: list[str] = []
        for fragment in fragment_mzs:
            loss = precursor - fragment
            for neutral_loss in DEFAULT_NEUTRAL_LOSSES:
                if abs(loss - neutral_loss) <= args.neutral_loss_tolerance_da:
                    loss_hits.append(f"{fragment:.4f}(-{neutral_loss:.1f})")
        loss_hits = sorted(set(loss_hits))

        if diagnostic_hits and loss_hits:
            evidence.append("diagnostic_aglycone:" + ",".join(diagnostic_hits[:5]))
            evidence.append("neutral_loss:" + ",".join(loss_hits[:5]))
            if not annotations:
                annotations.append("anthocyanin/flavonoid glycoside feature")

        if not evidence:
            continue

        rows.append(
            {
                "feature_id": entry.get("feature_id", ""),
                "rt_min": f"{entry.get('rt_min', 0.0):.4f}",
                "precursor_mz": f"{precursor:.6f}",
                "adduct": entry.get("adduct", ""),
                "ion_mode": entry.get("ion_mode", ""),
                "height": entry.get("height", ""),
                "area": entry.get("area", ""),
                "num_ms2_peaks": len(positive_peaks),
                "target_mz_hit_count": target_hit_count,
                "expected_fragment_hit_count": expected_fragment_hit_count,
                "candidate_annotations": "; ".join(dict.fromkeys(annotations)),
                "top_ms2_fragments": ", ".join(f"{mz:.4g}:{intensity:.0f}" for mz, intensity in sorted(positive_peaks, key=lambda item: item[1], reverse=True)[:10]),
                "screening_evidence": "; ".join(dict.fromkeys(evidence)),
                "screening_source": "feature_first_msdial_mdmsp_not_previous_candidate_table",
            }
        )

    rows.sort(key=lambda row: (float(row["rt_min"]), float(row["precursor_mz"])))
    candidates_csv = out_dir / "feature_first_fresh_initial_screening_candidates.csv"
    fieldnames = list(rows[0].keys()) if rows else [
        "feature_id",
        "rt_min",
        "precursor_mz",
        "candidate_annotations",
        "screening_evidence",
        "screening_source",
    ]
    with candidates_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    count_rows = [
        {
            "metric": "input_feature_spectra_total",
            "count": len(entries),
            "meaning": "all feature spectra in the MS-DIAL MSP export",
        },
        {
            "metric": "features_with_min_ms2_peaks_screened",
            "count": sum(1 for entry in entries if len([(mz, intensity) for mz, intensity in entry.get("peaks", []) if intensity > 0]) >= args.min_ms2_peaks),
            "meaning": f"feature spectra with at least {args.min_ms2_peaks} nonzero MS2 peaks",
        },
        {
            "metric": "fresh_initial_screening_rows",
            "count": len(rows),
            "meaning": "new feature-first high-recall initial screening rows; not derived from a previous candidate table",
        },
        {
            "metric": "target_mz_rows",
            "count": sum(1 for row in rows if int(row["target_mz_hit_count"]) > 0),
            "meaning": f"rows matching a target precursor within {args.ppm:g} ppm",
        },
        {
            "metric": "target_mz_plus_expected_fragment_rows",
            "count": sum(1 for row in rows if int(row["target_mz_hit_count"]) > 0 and int(row["expected_fragment_hit_count"]) > 0),
            "meaning": "rows with target precursor and expected diagnostic fragment evidence",
        },
        {
            "metric": "generic_class_only_rows",
            "count": sum(1 for row in rows if row["candidate_annotations"] == "anthocyanin/flavonoid glycoside feature"),
            "meaning": "broad class rows with diagnostic fragment/loss evidence but no target precursor match",
        },
    ]
    summary_csv = out_dir / "feature_first_fresh_initial_screening_count_summary.csv"
    with summary_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["metric", "count", "meaning"])
        writer.writeheader()
        writer.writerows(count_rows)

    manifest = {
        "tool": "build_feature_first_fresh_screening.py",
        "status": "complete",
        "input_mdmsp": str(mdmsp),
        "old_candidate_table_used_as_input": False,
        "parameters": {
            "ppm": args.ppm,
            "fragment_tolerance_da": args.fragment_tolerance_da,
            "neutral_loss_tolerance_da": args.neutral_loss_tolerance_da,
            "min_ms2_peaks": args.min_ms2_peaks,
        },
        "outputs": {
            "candidates_csv": str(candidates_csv),
            "count_summary_csv": str(summary_csv),
        },
        "counts": {row["metric"]: row["count"] for row in count_rows},
        "interpretation": [
            "This is a feature-first high-recall initial screening pool.",
            "It is not a manuscript-main table and it is expected to contain false positives.",
            "Run feature-MS2 same-peak, EIC/PeakView, isotope/adduct grouping, and evidence gates before final reporting.",
        ],
    }
    manifest_json = out_dir / "feature_first_fresh_initial_screening_summary.json"
    manifest_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
