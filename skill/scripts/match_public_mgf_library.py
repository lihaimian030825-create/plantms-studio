from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from annotation_name_utils import exact_name_requires_isomer_protection, family_key, normalize_name


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def to_float(value: str | None, default: float | None = 0.0) -> float | None:
    if value in (None, "", "null", "None", "N/A"):
        return default
    try:
        return float(str(value).split()[0])
    except ValueError:
        return default


def parse_feature_fragments(text: str | None, top_n: int) -> list[tuple[float, float]]:
    if not text:
        return []
    out: list[tuple[float, float]] = []
    for token in re.split(r"[;\s]+", text.strip()):
        if ":" not in token:
            continue
        mz_text, intensity_text = token.split(":", 1)
        mz = to_float(mz_text, None)
        intensity = to_float(intensity_text, None)
        if mz is not None and intensity is not None and intensity > 0:
            out.append((mz, intensity))
    return sorted(out, key=lambda item: item[1], reverse=True)[:top_n]


def normalize_peaks(peaks: list[tuple[float, float]], top_n: int, min_relative: float) -> list[tuple[float, float]]:
    if not peaks:
        return []
    max_i = max(i for _, i in peaks)
    if max_i <= 0:
        return []
    filtered = [(mz, i) for mz, i in peaks if i / max_i >= min_relative]
    return sorted(filtered, key=lambda item: item[1], reverse=True)[:top_n]


def binned_vector(peaks: list[tuple[float, float]], bin_size: float) -> dict[int, float]:
    vec: dict[int, float] = defaultdict(float)
    if not peaks:
        return {}
    max_i = max(i for _, i in peaks) or 1.0
    for mz, intensity in peaks:
        vec[round(mz / bin_size)] += math.sqrt(intensity / max_i)
    return dict(vec)


def cosine(a: dict[int, float], b: dict[int, float]) -> tuple[float, int]:
    if not a or not b:
        return 0.0, 0
    shared = set(a) & set(b)
    if not shared:
        return 0.0, 0
    dot = sum(a[k] * b[k] for k in shared)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0, 0
    return dot / (norm_a * norm_b), len(shared)


def load_matchms_pair_scorer(mode: str, tolerance: float) -> Callable[[list[tuple[float, float]], list[tuple[float, float]], float, float], tuple[float, int]]:
    try:
        import numpy as np
        from matchms import Spectrum
        from matchms.similarity import CosineGreedy, ModifiedCosineGreedy
    except Exception as exc:
        raise RuntimeError(f"matchms backend requested but matchms could not be imported: {exc}") from exc

    similarity = ModifiedCosineGreedy(tolerance=tolerance) if mode == "modified-cosine" else CosineGreedy(tolerance=tolerance)

    def as_spectrum(peaks: list[tuple[float, float]], precursor_mz: float) -> Spectrum | None:
        if not peaks:
            return None
        sorted_peaks = sorted(peaks, key=lambda item: item[0])
        mz = np.array([item[0] for item in sorted_peaks], dtype=float)
        intensities = np.array([item[1] for item in sorted_peaks], dtype=float)
        return Spectrum(mz=mz, intensities=intensities, metadata={"precursor_mz": precursor_mz})

    def score(query_peaks: list[tuple[float, float]], library_peaks: list[tuple[float, float]], query_mz: float, library_mz: float) -> tuple[float, int]:
        query = as_spectrum(query_peaks, query_mz)
        library = as_spectrum(library_peaks, library_mz)
        if query is None or library is None:
            return 0.0, 0
        result = similarity.pair(query, library)
        if hasattr(result, "dtype") and getattr(result.dtype, "names", None):
            return float(result["score"]), int(result["matches"])
        if hasattr(result, "item"):
            item = result.item()
            if isinstance(item, tuple) and len(item) >= 2:
                return float(item[0]), int(item[1])
        return float(result[0]), int(result[1])

    return score


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def polarity_from_ionmode(text: str) -> str:
    t = text.lower()
    if "neg" in t:
        return "NEG"
    if "pos" in t:
        return "POS"
    return ""


def clean_name(name: str) -> str:
    name = name.strip().strip('"')
    name = re.sub(r"^[A-Za-z0-9_-]+:", "", name)
    name = re.sub(r"\s+\[[^\]]+\][+-]?$", "", name)
    name = re.sub(r"\s+M[+-]H.*$", "", name)
    return name.strip()


def normalize_adduct(value: str) -> str:
    return re.sub(r"[^A-Z0-9+-]+", "", (value or "").upper())


def structure_key(spectrum: dict[str, object]) -> str:
    inchikey = str(spectrum.get("inchikey", "")).strip().upper()
    if inchikey:
        return inchikey.split("-", 1)[0]
    inchi = str(spectrum.get("inchi", "")).strip()
    if inchi:
        return inchi
    smiles = str(spectrum.get("smiles", "")).strip()
    if smiles:
        return smiles
    return normalize_name(str(spectrum.get("name", "")))


def exact_structure_key(spectrum: dict[str, object]) -> str:
    inchikey = str(spectrum.get("inchikey", "")).strip().upper()
    if inchikey:
        return "inchikey:" + inchikey
    inchi = str(spectrum.get("inchi", "")).strip()
    if inchi:
        return "inchi:" + inchi
    smiles = str(spectrum.get("smiles", "")).strip()
    if smiles:
        return "smiles:" + smiles
    return "name:" + normalize_name(str(spectrum.get("name", "")))


def structure_name_index(spectra: list[dict[str, object]]) -> dict[str, set[str]]:
    index: dict[str, set[str]] = defaultdict(set)
    for spectrum in spectra:
        key = exact_structure_key(spectrum)
        name = normalize_name(str(spectrum.get("name", "")))
        if key and name:
            index[key].add(name)
    return dict(index)


def formula_structure_index(spectra: list[dict[str, object]]) -> dict[str, set[str]]:
    index: dict[str, set[str]] = defaultdict(set)
    for spectrum in spectra:
        formula = re.sub(r"\s+", "", str(spectrum.get("formula", ""))).upper()
        key = structure_key(spectrum)
        if formula and key:
            index[formula].add(key)
    return dict(index)


def decoy_peaks(peaks: list[tuple[float, float]], precursor_mz: float) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    ceiling = max(20.0, precursor_mz - 1.0)
    for index, (mz, intensity) in enumerate(peaks):
        shift = 7.137 + (index % 7) * 2.173
        shifted = mz + shift
        if shifted >= ceiling:
            shifted = max(5.0, mz - shift)
        out.append((shifted, intensity))
    return out


def parse_mgf(path: Path, top_fragments: int, min_relative: float) -> list[dict[str, object]]:
    spectra: list[dict[str, object]] = []
    meta: dict[str, str] = {}
    peaks: list[tuple[float, float]] = []
    in_block = False

    def finish() -> None:
        nonlocal meta, peaks
        pepmass = to_float(meta.get("PEPMASS"), None)
        if pepmass is None:
            meta, peaks = {}, []
            return
        norm_peaks = normalize_peaks(peaks, top_fragments, min_relative)
        if len(norm_peaks) < 3:
            meta, peaks = {}, []
            return
        ionmode = meta.get("IONMODE", "")
        name = meta.get("NAME") or meta.get("TITLE") or ""
        spectra.append(
            {
                "library_file": path.name,
                "library_name": path.stem,
                "precursor_mz": float(pepmass),
                "polarity": polarity_from_ionmode(ionmode),
                "name": clean_name(name),
                "raw_name": name.strip(),
                "formula": meta.get("FORMULA", ""),
                "smiles": meta.get("SMILES", ""),
                "inchi": meta.get("INCHI", ""),
                "inchikey": meta.get("INCHIKEY", ""),
                "spectrum_id": meta.get("SPECTRUMID", ""),
                "usi": meta.get("USI", ""),
                "library_quality": meta.get("LIBRARYQUALITY", ""),
                "license": meta.get("LICENSE", ""),
                "source": meta.get("SOURCE", ""),
                "source_url": meta.get("SOURCEURL", ""),
                "adduct": meta.get("ADDUCT", ""),
                "collision_energy": meta.get("COLLISIONENERGY", ""),
                "instrument": meta.get("INSTRUMENT", ""),
                "instrument_type": meta.get("INSTRUMENTTYPE", ""),
                "compound_class": meta.get("COMPOUNDCLASS", ""),
                "peaks": norm_peaks,
            }
        )
        meta, peaks = {}, []

    with path.open(encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            upper = line.upper()
            if upper == "BEGIN IONS":
                in_block = True
                meta, peaks = {}, []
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
                mz = to_float(parts[0], None)
                intensity = to_float(parts[1], None)
                if mz is not None and intensity is not None and intensity > 0:
                    peaks.append((mz, intensity))
    return spectra


def mz_bin(mz: float, bin_width: float) -> int:
    return int(mz / bin_width)


def candidate_bins(mz: float, ppm: float, bin_width: float) -> range:
    delta = mz * ppm / 1_000_000.0
    return range(mz_bin(mz - delta, bin_width), mz_bin(mz + delta, bin_width) + 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Match discovery MS2 features against public MGF spectral libraries.")
    parser.add_argument("--features", required=True)
    parser.add_argument("--libraries", nargs="+", required=True)
    parser.add_argument(
        "--identity-catalogs",
        nargs="*",
        default=[],
        help="Complete catalogs used only to detect formula-level structural ambiguity.",
    )
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--top-features", type=int, default=0, help="0 keeps all features")
    parser.add_argument("--top-fragments", type=int, default=80)
    parser.add_argument("--min-relative", type=float, default=0.01)
    parser.add_argument("--precursor-ppm", type=float, default=15.0)
    parser.add_argument("--bin-size", type=float, default=0.05)
    parser.add_argument("--mz-bin-width", type=float, default=0.02)
    parser.add_argument("--min-cosine", type=float, default=0.60)
    parser.add_argument("--min-shared", type=int, default=3)
    parser.add_argument("--top-matches-per-feature", type=int, default=3)
    parser.add_argument("--decoy-margin", type=float, default=0.05)
    parser.add_argument(
        "--isomer-unambiguous-min-cosine",
        type=float,
        default=0.85,
        help="A formula with multiple catalog structures needs at least this score for an exact tentative name.",
    )
    parser.add_argument("--disable-decoy", action="store_true")
    parser.add_argument("--similarity-backend", choices=["custom", "matchms"], default="custom")
    parser.add_argument("--matchms-mode", choices=["cosine", "modified-cosine"], default="cosine")
    args = parser.parse_args()

    matchms_scorer = None
    if args.similarity_backend == "matchms":
        matchms_scorer = load_matchms_pair_scorer(args.matchms_mode, args.bin_size)

    feature_rows = read_csv(Path(args.features))
    feature_rows = sorted(
        feature_rows,
        key=lambda row: max(to_float(row.get("cluster_max_area"), 0.0) or 0.0, to_float(row.get("area"), 0.0) or 0.0),
        reverse=True,
    )
    if args.top_features > 0:
        feature_rows = feature_rows[: args.top_features]

    library_spectra: list[dict[str, object]] = []
    for lib in args.libraries:
        library_spectra.extend(parse_mgf(Path(lib), args.top_fragments, args.min_relative))
    identity_spectra = list(library_spectra)
    for catalog in args.identity_catalogs:
        identity_spectra.extend(parse_mgf(Path(catalog), args.top_fragments, args.min_relative))
    formula_structures = formula_structure_index(identity_spectra)
    structure_names = structure_name_index(identity_spectra)

    lib_index: dict[tuple[str, int], list[dict[str, object]]] = defaultdict(list)
    for spectrum in library_spectra:
        mz = float(spectrum["precursor_mz"])
        pol = str(spectrum.get("polarity", ""))
        if args.similarity_backend == "custom":
            vec = binned_vector(spectrum["peaks"], args.bin_size)  # type: ignore[arg-type]
            spectrum["vector"] = vec
            spectrum["decoy_vector"] = binned_vector(
                decoy_peaks(spectrum["peaks"], mz),  # type: ignore[arg-type]
                args.bin_size,
            )
        bins = candidate_bins(mz, args.precursor_ppm, args.mz_bin_width)
        for b in bins:
            lib_index[(pol, b)].append(spectrum)

    matches: list[dict[str, str]] = []
    processed_features = 0
    features_with_ms2 = 0
    features_with_match = 0
    rejections: list[dict[str, str]] = []
    competitions: list[dict[str, float | str]] = []
    for idx, row in enumerate(feature_rows, start=1):
        precursor = to_float(row.get("precursor_mz") or row.get("representative_mz"), None)
        if precursor is None:
            continue
        fragments = parse_feature_fragments(row.get("top_ms2_fragments") or row.get("matched_fragments"), args.top_fragments)
        processed_features += 1
        if len(fragments) < 3:
            rejections.append({
                "feature_id": row.get("feature_id") or row.get("peak_id", ""),
                "precursor_mz": f"{precursor:.6f}",
                "polarity": row.get("polarity", ""),
                "rejection_reason": "fewer_than_three_query_fragments",
                "best_target_score": "0.000",
                "best_decoy_score": "0.000",
            })
            continue
        features_with_ms2 += 1
        query_vec = binned_vector(fragments, args.bin_size) if args.similarity_backend == "custom" else {}
        polarity = row.get("polarity", "")
        candidates: dict[int, dict[str, object]] = {}
        for b in candidate_bins(precursor, args.precursor_ppm, args.mz_bin_width):
            if polarity in {"POS", "NEG"}:
                candidate_groups = [lib_index.get((polarity, b), []), lib_index.get(("", b), [])]
            else:
                candidate_groups = [
                    lib_index.get(("POS", b), []),
                    lib_index.get(("NEG", b), []),
                    lib_index.get(("", b), []),
                ]
            for group in candidate_groups:
                for spectrum in group:
                    candidates[id(spectrum)] = spectrum
        row_matches: list[dict[str, str]] = []
        best_target_score = 0.0
        best_decoy_score = 0.0
        for spectrum in candidates.values():
            lib_mz = float(spectrum["precursor_mz"])
            err = ppm_error(precursor, lib_mz)
            if abs(err) > args.precursor_ppm:
                continue
            query_adduct = normalize_adduct(row.get("adduct") or row.get("precursor_type") or "")
            library_adduct = normalize_adduct(str(spectrum.get("adduct", "")))
            if query_adduct and library_adduct and query_adduct != library_adduct:
                continue
            if matchms_scorer is not None:
                score, shared = matchms_scorer(fragments, spectrum["peaks"], precursor, lib_mz)  # type: ignore[arg-type]
                decoy_score, _decoy_shared = matchms_scorer(
                    fragments,
                    decoy_peaks(spectrum["peaks"], lib_mz),  # type: ignore[arg-type]
                    precursor,
                    lib_mz,
                )
            else:
                score, shared = cosine(query_vec, spectrum["vector"])  # type: ignore[arg-type]
                decoy_score, _decoy_shared = cosine(query_vec, spectrum["decoy_vector"])  # type: ignore[arg-type]
            best_target_score = max(best_target_score, score)
            best_decoy_score = max(best_decoy_score, decoy_score)
            if score < args.min_cosine or shared < args.min_shared:
                continue
            formula = re.sub(r"\s+", "", str(spectrum.get("formula", ""))).upper()
            formula_structure_count = len(formula_structures.get(formula, set())) if formula else 0
            structure_name_count = len(structure_names.get(exact_structure_key(spectrum), set()))
            named_isomer_guard = exact_name_requires_isomer_protection(str(spectrum.get("name", "")))
            catalog_name_guard = structure_name_count > 1
            catalog_isomer_guard = formula_structure_count > 1 and score < args.isomer_unambiguous_min_cosine
            exact_name_blocked = named_isomer_guard or catalog_name_guard or catalog_isomer_guard
            if named_isomer_guard:
                ambiguity_reason = "name_or_substitution_isomer_not_resolved"
            elif catalog_name_guard:
                ambiguity_reason = "same_structure_identifier_has_multiple_non_synonymous_names"
            elif catalog_isomer_guard:
                ambiguity_reason = "multiple_catalog_structures_share_formula_and_similarity_below_isomer_gate"
            else:
                ambiguity_reason = ""
            row_matches.append(
                {
                    "feature_rank": str(idx),
                    "source_file": row.get("source_file", ""),
                    "sample_group": row.get("sample_group", ""),
                    "polarity": polarity,
                    "feature_id": row.get("feature_id") or row.get("peak_id", ""),
                    "peak_id": row.get("peak_id") or row.get("feature_id", ""),
                    "rt_min": row.get("rt_min") or row.get("representative_rt_min", ""),
                    "feature_mz": f"{precursor:.6f}",
                    "library_mz": f"{lib_mz:.6f}",
                    "mass_error_ppm": f"{err:.2f}",
                    "cosine": f"{score:.3f}",
                    "shared_bins": str(shared),
                    "feature_area": row.get("cluster_max_area") or row.get("area", ""),
                    "existing_annotation": row.get("annotation") or row.get("candidate_name", ""),
                    "existing_class": row.get("class") or row.get("chemical_class", ""),
                    "library_compound": str(spectrum.get("name", "")),
                    "library_conservative_name": (
                        family_key(str(spectrum.get("name", ""))) + " / isomer"
                        if named_isomer_guard or catalog_name_guard
                        else f"{formula} structural isomer candidate"
                        if catalog_isomer_guard
                        else str(spectrum.get("name", ""))
                    ),
                    "library_normalized_name": normalize_name(str(spectrum.get("name", ""))),
                    "library_exact_name_blocked": "yes" if exact_name_blocked else "no",
                    "library_isomer_ambiguity": family_key(str(spectrum.get("name", ""))) if named_isomer_guard or catalog_name_guard else f"{formula} structural isomers" if catalog_isomer_guard else "",
                    "library_isomer_ambiguity_reason": ambiguity_reason,
                    "library_formula_structure_count": str(formula_structure_count),
                    "library_structure_name_count": str(structure_name_count),
                    "library_raw_name": str(spectrum.get("raw_name", "")),
                    "library": str(spectrum.get("library_name", "")),
                    "library_file": str(spectrum.get("library_file", "")),
                    "library_quality": str(spectrum.get("library_quality", "")),
                    "library_license": str(spectrum.get("license", "")),
                    "library_source": str(spectrum.get("source", "")),
                    "library_source_url": str(spectrum.get("source_url", "")),
                    "library_adduct": str(spectrum.get("adduct", "")),
                    "library_collision_energy": str(spectrum.get("collision_energy", "")),
                    "library_instrument": str(spectrum.get("instrument", "")),
                    "library_instrument_type": str(spectrum.get("instrument_type", "")),
                    "library_compound_class": str(spectrum.get("compound_class", "")),
                    "formula": str(spectrum.get("formula", "")),
                    "smiles": str(spectrum.get("smiles", "")),
                    "inchi": str(spectrum.get("inchi", "")),
                    "library_inchikey": str(spectrum.get("inchikey", "")),
                    "spectrum_id": str(spectrum.get("spectrum_id", "")),
                    "usi": str(spectrum.get("usi", "")),
                    "evidence_level": "Public MS/MS library match",
                    "similarity_backend": args.similarity_backend,
                    "similarity_mode": args.matchms_mode if args.similarity_backend == "matchms" else "custom_binned_cosine",
                }
            )
        row_matches.sort(key=lambda m: (float(m["cosine"]), int(m["shared_bins"]), -abs(float(m["mass_error_ppm"]))), reverse=True)
        target_wins = best_target_score > best_decoy_score + args.decoy_margin or args.disable_decoy
        competitions.append({
            "feature_id": row.get("feature_id") or row.get("peak_id", ""),
            "target": best_target_score,
            "decoy": best_decoy_score,
            "winner": "target" if target_wins else "decoy_or_margin_fail",
        })
        if row_matches and not target_wins:
            rejections.append({
                "feature_id": row.get("feature_id") or row.get("peak_id", ""),
                "precursor_mz": f"{precursor:.6f}",
                "polarity": polarity,
                "rejection_reason": "empirical_decoy_competition_failed",
                "best_target_score": f"{best_target_score:.3f}",
                "best_decoy_score": f"{best_decoy_score:.3f}",
            })
            continue
        if row_matches:
            features_with_match += 1
            for match in row_matches[: args.top_matches_per_feature]:
                match["best_decoy_score"] = f"{best_decoy_score:.3f}"
                match["target_decoy_margin"] = f"{float(match['cosine']) - best_decoy_score:.3f}"
                matches.append(match)
        else:
            reason = "no_precursor_polarity_adduct_candidate" if not candidates else "library_score_or_shared_fragment_below_threshold"
            rejections.append({
                "feature_id": row.get("feature_id") or row.get("peak_id", ""),
                "precursor_mz": f"{precursor:.6f}",
                "polarity": polarity,
                "rejection_reason": reason,
                "best_target_score": f"{best_target_score:.3f}",
                "best_decoy_score": f"{best_decoy_score:.3f}",
            })

    accepted_top_scores = sorted(
        {row["feature_id"]: float(row["cosine"]) for row in matches}.items(),
        key=lambda item: item[1],
        reverse=True,
    )
    q_by_feature: dict[str, float] = {}
    for feature_id, threshold in accepted_top_scores:
        target_count = sum(float(item["target"]) >= threshold and item["winner"] == "target" for item in competitions)
        decoy_count = sum(float(item["decoy"]) >= threshold and item["winner"] != "target" for item in competitions)
        q_by_feature[feature_id] = min(1.0, (decoy_count + 1.0) / max(1.0, float(target_count)))
    for match in matches:
        match["empirical_decoy_q_value"] = f"{q_by_feature.get(match['feature_id'], 1.0):.4f}"
        match["false_positive_control"] = "empirical_decoy_competition_not_formal_fdr"

    fields = [
        "feature_rank", "source_file", "sample_group", "polarity", "feature_id", "peak_id", "rt_min",
        "feature_mz", "library_mz", "mass_error_ppm", "cosine", "shared_bins",
        "feature_area", "existing_annotation", "existing_class", "library_compound", "library_conservative_name",
        "library_normalized_name", "library_exact_name_blocked", "library_isomer_ambiguity",
        "library_isomer_ambiguity_reason", "library_formula_structure_count", "library_structure_name_count",
        "library_raw_name", "library", "library_file", "library_quality", "library_license", "library_source",
        "library_source_url", "library_adduct", "library_collision_energy", "library_instrument",
        "library_instrument_type", "library_compound_class", "formula",
        "smiles", "inchi", "library_inchikey", "spectrum_id", "usi", "evidence_level", "similarity_backend", "similarity_mode",
        "best_decoy_score", "target_decoy_margin", "empirical_decoy_q_value", "false_positive_control",
    ]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "public_library_feature_matches.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(matches)
    rejection_fields = [
        "feature_id", "precursor_mz", "polarity", "rejection_reason", "best_target_score", "best_decoy_score",
    ]
    with (out_dir / "public_library_unknown_rejections.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=rejection_fields)
        writer.writeheader()
        writer.writerows(rejections)
    with (out_dir / "public_library_match_metrics.txt").open("w", encoding="utf-8") as f:
        f.write("public_library_match_metrics\n")
        f.write(f"features_processed={processed_features}\n")
        f.write(f"features_with_ms2={features_with_ms2}\n")
        f.write(f"features_with_public_library_match={features_with_match}\n")
        f.write(f"match_rows={len(matches)}\n")
        f.write(f"library_spectra_loaded={len(library_spectra)}\n")
        f.write(f"libraries={';'.join(Path(x).name for x in args.libraries)}\n")
        f.write(f"precursor_ppm={args.precursor_ppm}\n")
        f.write(f"min_cosine={args.min_cosine}\n")
        f.write(f"min_shared={args.min_shared}\n")
        f.write(f"decoy_margin={args.decoy_margin}\n")
        f.write(f"isomer_unambiguous_min_cosine={args.isomer_unambiguous_min_cosine}\n")
        f.write(f"unknown_rejections={len(rejections)}\n")
        f.write(f"similarity_backend={args.similarity_backend}\n")
        f.write(f"similarity_mode={args.matchms_mode if args.similarity_backend == 'matchms' else 'custom_binned_cosine'}\n")
    manifest = {
        "status": "complete_public_msms_library_matching",
        "features_processed": processed_features,
        "features_with_ms2": features_with_ms2,
        "features_with_public_library_match": features_with_match,
        "match_rows": len(matches),
        "unknown_rejections": len(rejections),
        "library_spectra_loaded": len(library_spectra),
        "libraries": [str(Path(item)) for item in args.libraries],
        "parameters": {
            "precursor_ppm": args.precursor_ppm,
            "min_cosine": args.min_cosine,
            "min_shared": args.min_shared,
            "decoy_margin": args.decoy_margin,
            "isomer_unambiguous_min_cosine": args.isomer_unambiguous_min_cosine,
            "identity_catalogs": [str(Path(item)) for item in args.identity_catalogs],
            "false_positive_control": "empirical_decoy_competition_not_formal_fdr",
            "similarity_backend": args.similarity_backend,
            "similarity_mode": args.matchms_mode if args.similarity_backend == "matchms" else "custom_binned_cosine",
        },
    }
    (out_dir / "public_library_match_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "public_library_target_decoy_summary.json").write_text(
        json.dumps(
            {
                "status": "complete_empirical_target_decoy_screen",
                "feature_competitions": len(competitions),
                "target_wins": sum(item["winner"] == "target" for item in competitions),
                "decoy_or_margin_failures": sum(item["winner"] != "target" for item in competitions),
                "interpretation": "Empirical decoy competition screens weak matches; q-values are not a validated metabolomics FDR.",
            },
            ensure_ascii=True,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {out_dir / 'public_library_feature_matches.csv'} ({len(matches)} matches)")


if __name__ == "__main__":
    main()
