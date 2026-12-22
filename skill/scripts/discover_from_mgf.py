from __future__ import annotations

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path

MSI_LEVEL_BY_CONFIDENCE = {
    "rule_ms2": "MSI Level 2/3 candidate",
    "class_ms2": "MSI Level 3 class",
    "mass_match_only": "MSI Level 4 MS1 match",
    "unknown_ms2": "unknown MS2 feature",
    "unknown_ms1": "unknown MS1 feature",
}


def load_common_targets() -> list[tuple[str, str, str, float, list[float], str]]:
    def parse_float(value: str | None) -> float | None:
        if value in (None, "", "null", "None"):
            return None
        try:
            return float(str(value).strip())
        except ValueError:
            return None

    targets: list[tuple[str, str, str, float, list[float], str]] = []
    target_csv = Path(__file__).resolve().parents[1] / "references" / "plant_literature_targets.csv"
    if target_csv.exists():
        with target_csv.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            for row in csv.DictReader(handle):
                precursor = parse_float(row.get("precursor_mz"))
                if precursor is None:
                    continue
                fragments = [
                    value
                    for value in (parse_float(item) for item in re.split(r"[;,| ]+", row.get("diagnostic_ms2", "")))
                    if value is not None
                ]
                if not fragments:
                    continue
                name = row.get("conservative_name") or row.get("possible_exact_name") or "literature target"
                targets.append(
                    (
                        (row.get("ion_mode") or "").upper(),
                        name,
                        row.get("compound_class") or "",
                        precursor,
                        fragments,
                        row.get("notes") or row.get("evidence_basis") or "plant_literature_targets",
                    )
                )
    if targets:
        return targets
    return [
        ("NEG", "caffeoylquinic acid isomer", "phenolic acid", 353.08781, [191.056, 179.035, 135.045], "fallback core target"),
        ("NEG", "quercetin glycoside isomer", "flavonol glycoside", 463.08820, [301.035], "fallback core target"),
        ("NEG", "naringenin", "flavanone", 271.06121, [119.050, 151.003], "fallback core target"),
        ("POS", "cyanidin hexoside isomer", "anthocyanin", 449.10824, [287.055], "fallback core target"),
    ]


COMMON_TARGETS = load_common_targets()


def to_float(value: str | None) -> float | None:
    if value in (None, "", "null", "None"):
        return None
    try:
        return float(str(value).split()[0])
    except ValueError:
        return None


def ppm(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def parse_mgf(path: Path) -> list[dict[str, object]]:
    spectra: list[dict[str, object]] = []
    meta: dict[str, str] = {}
    peaks: list[tuple[float, float]] = []
    in_block = False

    def finish() -> None:
        precursor = to_float(meta.get("PEPMASS"))
        rt_seconds = to_float(meta.get("RTINSECONDS"))
        if precursor is None or rt_seconds is None or not peaks:
            return
        spectra.append(
            {
                "title": meta.get("TITLE", ""),
                "rt_min": rt_seconds / 60.0,
                "precursor_mz": precursor,
                "peaks": sorted(peaks, key=lambda item: item[1], reverse=True),
            }
        )

    with path.open(encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            upper = line.upper()
            if upper == "BEGIN IONS":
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
                mz = to_float(parts[0])
                intensity = to_float(parts[1])
                if mz is not None and intensity is not None and intensity > 0:
                    peaks.append((mz, intensity))
    return spectra


def fragment_key(mz: float, bin_size: float) -> int:
    return round(mz / bin_size)


def merge_fragments(spectra: list[dict[str, object]], bin_size: float, top_n: int) -> list[tuple[float, float]]:
    bins: dict[int, tuple[float, float]] = {}
    for spectrum in spectra:
        for mz, intensity in spectrum["peaks"]:  # type: ignore[index]
            key = fragment_key(mz, bin_size)
            old = bins.get(key)
            if old is None or intensity > old[1]:
                bins[key] = (mz, intensity)
    return sorted(bins.values(), key=lambda item: item[1], reverse=True)[:top_n]


def cluster_spectra(
    spectra: list[dict[str, object]],
    mz_abs_tol: float,
    rt_gap_min: float,
    fragment_bin_size: float,
    top_n: int,
) -> list[dict[str, str]]:
    by_mz_bin: dict[int, list[dict[str, object]]] = defaultdict(list)
    for spectrum in spectra:
        by_mz_bin[round(float(spectrum["precursor_mz"]) / mz_abs_tol)].append(spectrum)

    features: list[dict[str, str]] = []
    for mz_bin, group in sorted(by_mz_bin.items()):
        group = sorted(group, key=lambda s: float(s["rt_min"]))
        current: list[dict[str, object]] = []
        for spectrum in group:
            if current and float(spectrum["rt_min"]) - float(current[-1]["rt_min"]) > rt_gap_min:
                features.append(make_feature(current, mz_bin, fragment_bin_size, top_n))
                current = []
            current.append(spectrum)
        if current:
            features.append(make_feature(current, mz_bin, fragment_bin_size, top_n))

    features.sort(key=lambda row: (float(row["rt_min"]), float(row["precursor_mz"])))
    for idx, row in enumerate(features, start=1):
        row["peak_id"] = f"F{idx:04d}"
    return features


def make_feature(
    spectra: list[dict[str, object]],
    mz_bin: int,
    fragment_bin_size: float,
    top_n: int,
) -> dict[str, str]:
    precursor_values = [float(s["precursor_mz"]) for s in spectra]
    rt_values = [float(s["rt_min"]) for s in spectra]
    fragments = merge_fragments(spectra, fragment_bin_size, top_n)
    return {
        "source_file": "",
        "sample_group": "",
        "polarity": "",
        "mz_cluster_bin": str(mz_bin),
        "spectra_in_feature": str(len(spectra)),
        "rt_min": f"{sum(rt_values) / len(rt_values):.4f}",
        "rt_start_min": f"{min(rt_values):.4f}",
        "rt_end_min": f"{max(rt_values):.4f}",
        "precursor_mz": f"{sum(precursor_values) / len(precursor_values):.6f}",
        "top_ms2_fragments": "; ".join(f"{mz:.4f}:{intensity:.0f}" for mz, intensity in fragments),
    }


def parse_fragments(text: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for token in re.split(r"[;\s]+", text.strip()):
        if not token or ":" not in token:
            continue
        mz_text, intensity_text = token.split(":", 1)
        mz = to_float(mz_text)
        intensity = to_float(intensity_text)
        if mz is not None and intensity is not None:
            out.append((mz, intensity))
    return out


def matched_fragments(observed: list[tuple[float, float]], expected: list[float], tol: float) -> list[float]:
    found: list[float] = []
    for target in expected:
        if any(abs(mz - target) <= tol for mz, _ in observed):
            found.append(target)
    return found


def infer_ion_mode(value: str) -> str:
    text = (value or "").upper()
    if "POS" in text or "POSITIVE" in text:
        return "POS"
    if "NEG" in text or "NEGATIVE" in text:
        return "NEG"
    return ""


def resolve_ion_mode(requested: str, inferred_text: str) -> tuple[str, str]:
    inferred = infer_ion_mode(inferred_text)
    requested = (requested or "AUTO").upper()
    if requested in {"NEG", "POS", "ALL"}:
        if inferred and requested in {"NEG", "POS"} and inferred != requested:
            return requested, f"filename_or_sample_label_suggests_{inferred}_but_authoritative_ion_mode_is_{requested}"
        return requested, "explicit_ion_mode"
    return inferred, "auto_inferred_from_filename" if inferred else "ion_mode_unknown"


def annotate_feature(row: dict[str, str], ppm_tol: float, fragment_tol: float, ion_mode: str = "") -> list[dict[str, str]]:
    precursor = to_float(row.get("precursor_mz"))
    if precursor is None:
        return []
    fragments = parse_fragments(row.get("top_ms2_fragments", ""))
    matches: list[dict[str, str]] = []
    for polarity, name, chem_class, target_mz, diagnostic, note in COMMON_TARGETS:
        if ion_mode and ion_mode.upper() != "ALL" and polarity.upper() != ion_mode.upper():
            continue
        mass_error = ppm(precursor, target_mz)
        if abs(mass_error) > ppm_tol:
            continue
        found = matched_fragments(fragments, diagnostic, fragment_tol)
        confidence = "rule_ms2" if found else "mass_match_only"
        if confidence != "rule_ms2":
            continue
        matches.append(
            {
                **row,
                "polarity": polarity,
                "annotation": name,
                "class": chem_class,
                "confidence": confidence,
                "matched_target_mz": f"{target_mz:.6f}",
                "mass_error_ppm": f"{mass_error:.2f}",
                "matched_fragments": "; ".join(f"{value:.4f}" for value in found),
                "evidence_note": note,
                "msi_level": MSI_LEVEL_BY_CONFIDENCE.get(confidence, "MSI Level 3/4 candidate"),
            }
        )
    return sorted(matches, key=lambda r: abs(float(r["mass_error_ppm"])))


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build peak-level LC-MS/MS discovery rows directly from an MGF file.")
    parser.add_argument("--mgf", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--source-file", default="")
    parser.add_argument("--sample-group", default="")
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--fragment-tol", type=float, default=0.03)
    parser.add_argument("--mz-abs-tol", type=float, default=0.01)
    parser.add_argument("--rt-gap-min", type=float, default=0.20)
    parser.add_argument("--fragment-bin-size", type=float, default=0.02)
    parser.add_argument("--top-fragments", type=int, default=80)
    parser.add_argument(
        "--ion-mode",
        default="AUTO",
        choices=["AUTO", "NEG", "POS", "ALL"],
        help="Authoritative ion mode for rule filtering. Use mzML scan metadata when available; AUTO only infers from names.",
    )
    parser.add_argument("--ion-mode-source", default="", help="Where the ion mode came from, e.g. mzML_scan_metadata.")
    args = parser.parse_args()

    spectra = parse_mgf(Path(args.mgf))
    features = cluster_spectra(spectra, args.mz_abs_tol, args.rt_gap_min, args.fragment_bin_size, args.top_fragments)
    ion_mode, ion_mode_note = resolve_ion_mode(
        args.ion_mode,
        " ".join([args.sample_group, args.source_file, Path(args.mgf).name]),
    )
    for row in features:
        row["source_file"] = args.source_file or Path(args.mgf).name
        row["sample_group"] = args.sample_group
        row["polarity"] = ion_mode if ion_mode in {"NEG", "POS"} else ""
        row["polarity_source"] = args.ion_mode_source or ("filename_or_sample_label" if args.ion_mode == "AUTO" else "explicit_argument")
        row["polarity_note"] = ion_mode_note

    annotated: list[dict[str, str]] = []
    explained_keys: set[str] = set()
    for row in features:
        hits = annotate_feature(row, args.ppm, args.fragment_tol, row.get("polarity", ""))
        annotated.extend(hits)
        if hits:
            explained_keys.add(row["peak_id"])

    all_fields = [
        "source_file", "sample_group", "polarity", "polarity_source", "polarity_note", "peak_id", "mz_cluster_bin", "spectra_in_feature",
        "rt_min", "rt_start_min", "rt_end_min", "precursor_mz", "top_ms2_fragments",
    ]
    match_fields = all_fields + [
        "annotation", "class", "confidence", "matched_target_mz", "mass_error_ppm",
        "matched_fragments", "evidence_note", "msi_level",
    ]
    out_dir = Path(args.out_dir)
    write_csv(out_dir / "mgf_all_features.csv", features, all_fields)
    write_csv(out_dir / "mgf_rule_matches.csv", annotated, match_fields)

    summary_rows = []
    for row in features:
        if row["peak_id"] in explained_keys:
            continue
        summary_rows.append({**row, "confidence": "unknown_ms2", "msi_level": MSI_LEVEL_BY_CONFIDENCE["unknown_ms2"]})
    write_csv(out_dir / "mgf_unknown_ms2_features.csv", summary_rows, all_fields + ["confidence", "msi_level"])

    with (out_dir / "mgf_discovery_metrics.txt").open("w", encoding="utf-8") as f:
        f.write("mgf_discovery_metrics\n")
        f.write(f"input_mgf={Path(args.mgf).name}\n")
        f.write(f"ms2_spectra={len(spectra)}\n")
        f.write(f"peak_level_features={len(features)}\n")
        f.write(f"rule_ms2_match_rows={len(annotated)}\n")
        f.write(f"features_with_rule_ms2={len(explained_keys)}\n")
        f.write(f"unknown_ms2_features={len(summary_rows)}\n")
        f.write(f"ppm={args.ppm}\n")
        f.write(f"fragment_tol={args.fragment_tol}\n")
        f.write(f"ion_mode={ion_mode}\n")
        f.write(f"ion_mode_source={args.ion_mode_source or ('filename_or_sample_label' if args.ion_mode == 'AUTO' else 'explicit_argument')}\n")
        f.write(f"ion_mode_note={ion_mode_note}\n")
    print(f"Wrote {out_dir / 'mgf_rule_matches.csv'} ({len(annotated)} rows)")


if __name__ == "__main__":
    main()
