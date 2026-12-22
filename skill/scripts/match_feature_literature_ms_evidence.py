#!/usr/bin/env python
"""Match current feature MS1/MS2 evidence to DOI-traceable literature rows."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from literature_screening_policy import (literature_gate_reason, check_library_snapshot,
                                        required_fragment_matches, declared_fragment_count_reason)
from run_group_ms_screening import fragment_pairs as exact_fragment_pairs


PRECISION_HIGH = "high_precision"
PRECISION_MEDIUM = "medium_precision_review"
PRECISION_LOW = "low_precision_screening_only"
PRECISION_UNKNOWN = "unknown_precision_review"
PRECISION_CLASSES = {PRECISION_HIGH, PRECISION_MEDIUM, PRECISION_LOW}
PRECISION_SORT_ORDER = {
    PRECISION_HIGH: 0,
    PRECISION_MEDIUM: 1,
    PRECISION_UNKNOWN: 2,
    PRECISION_LOW: 3,
}
MS1_MATCH_MODES = {"ppm", "decimal_places", "leading_three"}
MS2_MATCH_MODES = {"da", "decimal_places", "leading_three"}


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], fields: list[str]) -> str:
    for field in fields:
        value = str(row.get(field, "") or "").strip()
        if value:
            return value
    return ""


def number(value: str) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def parse_masses(value: str) -> list[float]:
    masses = []
    for token in re.findall(r"(?<![A-Za-z])\d{2,4}(?:\.\d+)?", str(value or "")):
        parsed = number(token)
        if parsed is not None and parsed > 20:
            masses.append(parsed)
    deduped = []
    for mass in masses:
        if not any(abs(mass - old) <= 0.005 for old in deduped):
            deduped.append(mass)
    return deduped


def parse_observed_fragment_masses(value: str) -> list[float]:
    """Read m/z from either plain lists or ``m/z:intensity`` peak pairs."""
    raw = str(value or "")
    if ":" in raw:
        numeric_pattern = r"[+-]?(?:\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|nan|inf)"
        pairs = re.findall(r"(" + numeric_pattern + r")\s*:\s*(" + numeric_pattern + r")", raw, re.I)
        masses = [number(mass) for mass, intensity in pairs
                  if number(intensity) is not None and number(intensity) > 0]
        masses = [mass for mass in masses if mass is not None and mass > 20]
        deduped: list[float] = []
        for mass in masses:
            if not any(abs(mass - old) <= 0.005 for old in deduped):
                deduped.append(mass)
        return deduped
    return parse_masses(raw)


def normalize_polarity(value: str) -> str:
    text = str(value or "").strip().upper()
    if text in {"POS", "POSITIVE", "+"} or ("[M" in text and text.endswith("+")):
        return "POS"
    if text in {"NEG", "NEGATIVE", "-"} or ("[M" in text and text.endswith("-")):
        return "NEG"
    return ""


def normalize_doi(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; ")


def truthy(value: str) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "verified", "reliable"}


def precursor_precision(evidence: dict[str, str]) -> dict[str, str]:
    reported_class = first(evidence, ["precursor_precision_class", "precursor_precision_status"]).lower()
    decimal_places = first(
        evidence,
        ["precursor_decimal_places", "precursor_original_decimal_places"],
    )
    cell_raw = first(
        evidence,
        ["precursor_cell_raw", "precursor_mz_raw", "precursor_original_text"],
    )
    if reported_class in PRECISION_CLASSES:
        precision_class = reported_class
        basis = "reported_precision_class"
    else:
        source_type = first(evidence, ["source_type"]).lower()
        explicitly_reliable = any(
            truthy(evidence.get(field, ""))
            for field in (
                "precursor_precision_reliable",
                "precursor_precision_verified",
                "curated_precursor_precision_reliable",
            )
        )
        if source_type == "existing_curated" and explicitly_reliable:
            precision_class = PRECISION_HIGH
            basis = "existing_curated_explicit_precision_verification"
        else:
            precision_class = PRECISION_UNKNOWN
            basis = "missing_or_unrecognized_precision_class"
    gate = "strong_partial_allowed" if precision_class == PRECISION_HIGH else "review_only"
    return {
        "class": precision_class,
        "reported_class": reported_class,
        "decimal_places": decimal_places,
        "cell_raw": cell_raw,
        "gate": gate,
        "basis": basis,
    }


def name_similarity(left: str, right: str) -> float:
    stop = {"candidate", "isomer", "related", "possible", "or", "and", "compound"}
    tokens_left = {token for token in re.findall(r"[a-z0-9]+", left.lower()) if token not in stop}
    tokens_right = {token for token in re.findall(r"[a-z0-9]+", right.lower()) if token not in stop}
    if not tokens_left or not tokens_right:
        return 0.0
    return len(tokens_left & tokens_right) / len(tokens_left | tokens_right)


def match_fragments(observed: list[float], reference: list[float], tolerance_da: float) -> list[tuple[float, float]]:
    return [(pair['observed_mz'], pair['reference_mz'])
            for pair in exact_fragment_pairs(observed, reference, tolerance_da)]


def decimal_bucket(value: float, places: int) -> Decimal:
    quantum = Decimal("1").scaleb(-places)
    return Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)


def leading_digits(value: float, count: int = 3) -> str:
    normalized = f"{abs(value):.12f}".rstrip("0").rstrip(".")
    digits = re.sub(r"\D", "", normalized)
    return digits[:count].ljust(count, "0")


def values_match_by_mode(
    observed: float,
    reference: float,
    *,
    mode: str,
    tolerance_da: float,
    decimal_places: int,
) -> bool:
    if mode in {"ppm", "da"}:
        return abs(observed - reference) <= tolerance_da
    if mode == "decimal_places":
        return decimal_bucket(observed, decimal_places) == decimal_bucket(reference, decimal_places)
    if mode == "leading_three":
        return leading_digits(observed) == leading_digits(reference)
    raise ValueError(f"unsupported_match_mode:{mode}")


def match_fragments_by_mode(
    observed: list[float],
    reference: list[float],
    *,
    mode: str,
    tolerance_da: float,
    decimal_places: int,
) -> list[tuple[float, float]]:
    if mode in {'ppm', 'da'}:
        return match_fragments(observed, reference, tolerance_da)
    pairs: list[tuple[float, float]] = []
    used: set[int] = set()
    for ref in reference:
        candidates = [
            (abs(obs - ref), index, obs)
            for index, obs in enumerate(observed)
            if index not in used
            and values_match_by_mode(
                obs,
                ref,
                mode=mode,
                tolerance_da=tolerance_da,
                decimal_places=decimal_places,
            )
        ]
        if not candidates:
            continue
        _, index, obs = min(candidates)
        used.add(index)
        pairs.append((obs, ref))
    return pairs


def has_strict_same_peak_evidence(feature: dict[str, str]) -> bool:
    """Require the current sample's chromatographic peak and linked MS2 to be closed."""
    values = [
        first(feature, ["same_peak_status"]),
        first(feature, ["human_like_same_peak_status"]),
        first(feature, ["candidate_same_peak_status"]),
    ]
    return any("strict_ms1_ms2_same_peak_pass" in value for value in values)


def score_match(
    feature: dict[str, str],
    evidence: dict[str, str],
    *,
    precursor_ppm: float,
    precursor_floor_da: float,
    fragment_tolerance_da: float,
    strong_min_fragment_coverage: float = 0.5,
    ms1_match_mode: str = "ppm",
    ms1_decimal_places: int = 3,
    ms2_match_mode: str = "da",
    ms2_decimal_places: int = 3,
) -> dict[str, Any] | None:
    if not has_strict_same_peak_evidence(feature):
        return None
    observed_mz = number(first(feature, ["precursor_mz", "observed_mz", "feature_mz", "mz"]))
    reference_mz = number(first(evidence, ["precursor_mz", "target_mz"]))
    if observed_mz is None or reference_mz is None or reference_mz <= 0:
        return None
    abs_error = abs(observed_mz - reference_mz)
    ppm_error = abs_error / reference_mz * 1_000_000.0
    allowed_da = max(precursor_floor_da, reference_mz * precursor_ppm / 1_000_000.0)
    ms1_rule_pass = values_match_by_mode(
        observed_mz,
        reference_mz,
        mode=ms1_match_mode,
        tolerance_da=allowed_da,
        decimal_places=ms1_decimal_places,
    )
    if not ms1_rule_pass:
        return None
    strict_precursor_pass = ppm_error <= precursor_ppm
    custom_match_mode = ms1_match_mode != "ppm" or ms2_match_mode != "da"

    observed_polarity = normalize_polarity(first(feature, ["ion_mode", "polarity", "adduct"]))
    reference_polarity = normalize_polarity(first(evidence, ["ion_mode", "polarity", "adduct"]))
    if observed_polarity and reference_polarity and observed_polarity != reference_polarity:
        return None
    polarity_status = "match" if observed_polarity and reference_polarity else "not_reported"

    observed_fragments = parse_observed_fragment_masses(
        feature.get("all_ms2_fragments", "") if "all_ms2_fragments" in feature else
        first(feature, ["top_ms2_fragments", "top3_ms2_fragments", "ms2_fragments", "diagnostic_fragment_hits"])
    )
    reference_fragments = parse_masses(first(evidence, ["diagnostic_ms2", "fragments", "target_diagnostic_fragments"]))
    observed_fragments = [v for v in observed_fragments if abs(v - observed_mz) > fragment_tolerance_da]
    reference_fragments = [v for v in reference_fragments if abs(v - reference_mz) > fragment_tolerance_da]
    if declared_fragment_count_reason(evidence, len(reference_fragments)):
        return None
    pairs = match_fragments_by_mode(
        observed_fragments,
        reference_fragments,
        mode=ms2_match_mode,
        tolerance_da=fragment_tolerance_da,
        decimal_places=ms2_decimal_places,
    )
    coverage = len(pairs) / len(reference_fragments) if reference_fragments else 0.0
    candidate_name = first(feature, ["assigned_conservative_name", "refined_compound_name", "initial_annotation"])
    literature_name = first(evidence, ["conservative_name", "compound_name", "compound_or_family"])
    possible_exact = first(evidence, ["possible_exact_name", "possible_exact_names"])
    name_score = max(name_similarity(candidate_name, literature_name), name_similarity(candidate_name, possible_exact))
    if name_score >= 0.5:
        name_relation = "agreement"
    elif name_score >= 0.2:
        name_relation = "partial_agreement"
    else:
        name_relation = "conflict_or_not_comparable"
    doi = normalize_doi(first(evidence, ["source_doi", "doi", "DOI"]))
    precursor_component = max(0.0, 40.0 * (1.0 - abs_error / allowed_da))
    fragment_component = min(35.0, len(pairs) * 10.0 + coverage * 10.0)
    polarity_component = 15.0 if polarity_status == "match" else 6.0
    provenance_component = 5.0 if doi else 0.0
    name_component = 5.0 * name_score
    total = precursor_component + fragment_component + polarity_component + provenance_component + name_component

    precision = precursor_precision(evidence)
    required = required_fragment_matches(len(reference_fragments))
    if custom_match_mode and doi and polarity_status == "match" and len(pairs) >= 2 and coverage >= strong_min_fragment_coverage:
        status = "custom_threshold_literature_screening_only"
    elif custom_match_mode and doi and len(pairs) >= 1:
        status = "custom_threshold_single_fragment_review"
    elif custom_match_mode and doi:
        status = "custom_threshold_precursor_only_review"
    elif custom_match_mode:
        status = "custom_threshold_missing_traceable_doi_review"
    elif not strict_precursor_pass:
        status = "literature_ms1_floor_rescue_review"
    elif precision["class"] == PRECISION_LOW:
        status = "literature_ms_match_low_precision_screening_only"
    elif precision["class"] == PRECISION_MEDIUM:
        status = "literature_ms_match_medium_precision_review"
    elif precision["class"] == PRECISION_UNKNOWN:
        status = "literature_ms_match_precision_unknown_review"
    elif polarity_status != "match":
        status = "literature_ms_match_polarity_unreported_review"
    elif doi and len(pairs) >= 2 and coverage >= strong_min_fragment_coverage:
        status = "strong_literature_ms_match"
    elif doi and len(pairs) >= 1:
        status = "partial_literature_ms_match"
    elif doi:
        status = "literature_precursor_only_match"
    elif len(pairs) >= 2:
        status = "ms_match_missing_traceable_doi"
    else:
        status = "precursor_only_missing_traceable_doi"
    return {
        "observed_mz": observed_mz,
        "reference_mz": reference_mz,
        "abs_error": abs_error,
        "ppm_error": ppm_error,
        "ms1_rule_pass": ms1_rule_pass,
        "strict_precursor_pass": strict_precursor_pass,
        "ms1_match_mode": ms1_match_mode,
        "ms1_match_value": precursor_ppm if ms1_match_mode == "ppm" else ms1_decimal_places if ms1_match_mode == "decimal_places" else 3,
        "ms2_match_mode": ms2_match_mode,
        "ms2_match_value": fragment_tolerance_da if ms2_match_mode == "da" else ms2_decimal_places if ms2_match_mode == "decimal_places" else 3,
        "custom_match_mode": custom_match_mode,
        "observed_polarity": observed_polarity,
        "reference_polarity": reference_polarity,
        "polarity_status": polarity_status,
        "observed_fragments": observed_fragments,
        "reference_fragments": reference_fragments,
        "pairs": pairs,
        "coverage": coverage,
        "name_score": name_score,
        "name_relation": name_relation,
        "doi": doi,
        "score": total,
        "status": status,
        "precision": precision,
        "required_fragment_matches": required,
        "adaptive_fragment_rule_pass": required is not None and len(pairs) >= required,
        "fragment_evidence_level": 'single_fragment_support' if len(reference_fragments) == 1 else 'multiple_fragment_support' if reference_fragments else 'no_fragment_support',
    }


def catalog_index(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {normalize_doi(first(row, ["doi", "DOI"])): row for row in rows if normalize_doi(first(row, ["doi", "DOI"]))}


class PrecursorIndex:
    """Select a conservative mass window; score_match remains authoritative."""

    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows
        ordered = []
        for ordinal, row in enumerate(rows):
            mass = number(first(row, ["precursor_mz", "target_mz"]))
            if mass is not None and mass > 0:
                ordered.append((mass, ordinal))
        ordered.sort()
        self.masses = [mass for mass, _ in ordered]
        self.ordinals = [ordinal for _, ordinal in ordered]

    def candidates(
        self, feature: dict[str, str], *, mode: str, ppm: float, floor_da: float,
    ) -> list[dict[str, str]]:
        # Rounded/leading-digit matching has different equivalence classes.
        # Preserve its existing exhaustive behavior rather than approximating it.
        epsilon = ppm / 1_000_000.0
        if mode != "ppm" or not math.isfinite(epsilon) or not 0 <= epsilon < 1 or not math.isfinite(floor_da) or floor_da < 0:
            return self.rows
        observed = number(first(feature, ["precursor_mz", "observed_mz", "feature_mz", "mz"]))
        if observed is None:
            return []
        if observed <= 0:
            return self.rows
        # The original gate uses reference_mz * ppm, not observed_mz * ppm.
        # Include both its ppm interval and the absolute-Da rescue interval.
        padding = max(1e-9, abs(observed) * 1e-12)
        lower = min(observed - floor_da, observed / (1 + epsilon)) - padding
        upper = max(observed + floor_da, observed / (1 - epsilon)) + padding
        left = bisect_left(self.masses, lower)
        right = bisect_right(self.masses, upper)
        # Preserve input ordering for equal-score ties and duplicate source rows.
        return [self.rows[i] for i in sorted(self.ordinals[left:right])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--literature-evidence", required=True, type=Path)
    parser.add_argument("--literature-corpus", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--precursor-ppm", type=float, default=10.0)
    parser.add_argument("--precursor-floor-da", type=float, default=0.01)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.5)
    parser.add_argument("--ms1-match-mode", choices=sorted(MS1_MATCH_MODES), default="ppm")
    parser.add_argument("--ms1-decimal-places", type=int, default=3)
    parser.add_argument("--ms2-match-mode", choices=sorted(MS2_MATCH_MODES), default="da")
    parser.add_argument("--ms2-decimal-places", type=int, default=3)
    parser.add_argument(
        "--strong-min-fragment-coverage",
        type=float,
        default=0.5,
        help="Minimum fraction of reported literature fragments shared by a strong match.",
    )
    parser.add_argument(
        "--min-shared-fragments",
        type=int,
        default=1,
        help="Minimum current-feature MS2 fragments matching a literature spectrum row.",
    )
    parser.add_argument("--top-matches", type=int, default=5)
    args = parser.parse_args()
    strong_min_fragment_coverage = max(
        0.5, min(float(args.strong_min_fragment_coverage), 1.0)
    )
    if not 0 <= args.ms1_decimal_places <= 6 or not 0 <= args.ms2_decimal_places <= 6:
        raise SystemExit("decimal_places_must_be_between_0_and_6")

    features = read_csv(args.features)
    check_library_snapshot(args.literature_evidence, require_manifest=True)
    input_evidence_rows = read_csv(args.literature_evidence)
    excluded_review_rows = [row for row in input_evidence_rows if literature_gate_reason(row)]
    evidence_rows = [row for row in input_evidence_rows if not literature_gate_reason(row)]
    precursor_index = PrecursorIndex(evidence_rows)
    evaluated_evidence_pairs = 0
    catalog = catalog_index(read_csv(args.literature_corpus))
    output: list[dict[str, str]] = []
    status_counts: Counter[str] = Counter()
    evidence_precision_counts: Counter[str] = Counter(
        precursor_precision(evidence)["class"] for evidence in evidence_rows
    )
    match_precision_counts: Counter[str] = Counter()
    precision_gate_counts: Counter[str] = Counter()
    matched_features: set[str] = set()
    strong_matched_features: set[str] = set()
    partial_matched_features: set[str] = set()
    precursor_only_candidates_excluded = 0
    missing_strict_same_peak_features = 0

    for feature in features:
        feature_id = first(feature, ["feature_id", "id", "peak_id"])
        candidate_name = first(feature, ["assigned_conservative_name", "refined_compound_name", "initial_annotation"])
        if not has_strict_same_peak_evidence(feature):
            missing_strict_same_peak_features += 1
            continue
        scored = []
        candidates = precursor_index.candidates(
            feature, mode=args.ms1_match_mode, ppm=args.precursor_ppm,
            floor_da=args.precursor_floor_da,
        )
        evaluated_evidence_pairs += len(candidates)
        for evidence in candidates:
            match = score_match(
                feature,
                evidence,
                precursor_ppm=args.precursor_ppm,
                precursor_floor_da=args.precursor_floor_da,
                fragment_tolerance_da=args.fragment_tolerance_da,
                strong_min_fragment_coverage=strong_min_fragment_coverage,
                ms1_match_mode=args.ms1_match_mode,
                ms1_decimal_places=args.ms1_decimal_places,
                ms2_match_mode=args.ms2_match_mode,
                ms2_decimal_places=args.ms2_decimal_places,
            )
            if match is None:
                continue
            if len(match["pairs"]) < max(1, args.min_shared_fragments):
                precursor_only_candidates_excluded += 1
                continue
            scored.append((match["score"], evidence, match))
        scored.sort(
            key=lambda item: (
                -len(item[2]["pairs"]),
                item[2]["ppm_error"],
                sum(abs(obs-ref) for obs,ref in item[2]['pairs']) / max(1,len(item[2]['pairs'])),
                PRECISION_SORT_ORDER[item[2]["precision"]["class"]],
                -item[0],
            )
        )
        for rank, (_, evidence, match) in enumerate(scored[: max(1, args.top_matches)], start=1):
            doi = match["doi"]
            paper = catalog.get(doi, {})
            pairs = match["pairs"]
            precision = match["precision"]
            row = {
                "feature_id": feature_id,
                "candidate_name": candidate_name,
                "match_rank": str(rank),
                "observed_precursor_mz": f"{match['observed_mz']:.6f}",
                "observed_polarity": match["observed_polarity"],
                "observed_fragments": ";".join(f"{value:.4f}" for value in match["observed_fragments"]),
                "literature_compound": first(evidence, ["conservative_name", "compound_name", "compound_or_family"]),
                "literature_possible_exact_name": first(evidence, ["possible_exact_name", "possible_exact_names"]),
                "literature_precursor_mz": f"{match['reference_mz']:.6f}",
                "literature_formula": first(evidence, ["formula", "molecular_formula"]),
                "literature_adduct": first(
                    evidence,
                    ["adduct", "formula_validation_adduct", "reported_adduct"],
                ),
                "literature_precursor_precision_class": precision["class"],
                "literature_precursor_reported_precision_class": precision["reported_class"],
                "literature_precursor_decimal_places": precision["decimal_places"],
                "literature_precursor_cell_raw": precision["cell_raw"],
                "literature_precursor_precision_gate": precision["gate"],
                "literature_precursor_precision_basis": precision["basis"],
                "literature_polarity": match["reference_polarity"],
                "literature_fragments": ";".join(f"{value:.4f}" for value in match["reference_fragments"]),
                "precursor_ppm_error": f"{match['ppm_error']:.4f}",
                "precursor_abs_da": f"{match['abs_error']:.6f}",
                "literature_ms1_match_mode": match["ms1_match_mode"],
                "literature_ms1_match_value": str(match["ms1_match_value"]),
                "literature_ms1_rule_pass": str(bool(match["ms1_rule_pass"])).lower(),
                "literature_precursor_strict_ppm_pass": str(bool(match["strict_precursor_pass"])).lower(),
                "literature_ms2_match_mode": match["ms2_match_mode"],
                "literature_ms2_match_value": str(match["ms2_match_value"]),
                "literature_custom_threshold_screening_only": str(bool(match["custom_match_mode"])).lower(),
                "matched_fragments": ";".join(f"{obs:.4f}~{ref:.4f}" for obs, ref in pairs),
                "shared_fragment_count": str(len(pairs)),
                "required_fragment_matches": str(match['required_fragment_matches'] or ''),
                "adaptive_fragment_rule_pass": str(match['adaptive_fragment_rule_pass']).lower(),
                "fragment_evidence_level": match['fragment_evidence_level'],
                "literature_fragment_count": str(len(match["reference_fragments"])),
                "fragment_coverage": f"{match['coverage']:.3f}",
                "name_similarity": f"{match['name_score']:.3f}",
                "candidate_name_relation": match["name_relation"],
                "literature_evidence_score": f"{match['score']:.3f}",
                "literature_match_status": match["status"],
                "source_id": first(evidence, ["source_id"]),
                "source_type": first(evidence, ["source_type"]),
                "distribution_scope": first(evidence, ["distribution_scope", "evidence_library_scope"]),
                "bundled_distribution_allowed": first(evidence, ["bundled_distribution_allowed"]),
                "doi": doi,
                "doi_url": f"https://doi.org/{doi}" if doi else "",
                "title": first(paper, ["title", "article_title"]) or first(evidence, ["article_title", "title"]),
                "journal": first(paper, ["journal"]) or first(evidence, ["journal"]),
                "year": first(paper, ["year"]) or first(evidence, ["year"]),
                "pmcid": first(evidence, ["pmcid"]),
                "fulltext_url": first(evidence, ["fulltext_url"]),
                "table_id": first(evidence, ["table_id"]),
                "table_label": first(evidence, ["table_label"]),
                "table_row_index": first(evidence, ["table_row_index"]),
                "source_location": first(evidence, ["source_location"]),
                "license": first(evidence, ["license"]),
                "license_url": first(evidence, ["license_url"]),
                "commercial_use_allowed": first(evidence, ["commercial_use_allowed"]),
                "xml_sha256": first(evidence, ["xml_sha256"]),
                "extraction_status": first(evidence, ["extraction_status"]),
                "evidence_use": first(evidence, ["evidence_use"]),
                "chemical_evidence_extracted": "true",
                "identity_use": "feature_linked_literature_support_not_confirmation",
            }
            output.append(row)
            status_counts[row["literature_match_status"]] += 1
            match_precision_counts[precision["class"]] += 1
            precision_gate_counts[precision["gate"]] += 1
            matched_features.add(feature_id)
            if row["literature_match_status"] == "strong_literature_ms_match":
                strong_matched_features.add(feature_id)
            elif row["literature_match_status"] == "partial_literature_ms_match":
                partial_matched_features.add(feature_id)

    fields = [
        "feature_id", "candidate_name", "match_rank", "observed_precursor_mz", "observed_polarity",
        "observed_fragments", "literature_compound", "literature_possible_exact_name",
        "literature_precursor_mz", "literature_formula", "literature_adduct",
        "literature_precursor_precision_class",
        "literature_precursor_reported_precision_class", "literature_precursor_decimal_places",
        "literature_precursor_cell_raw", "literature_precursor_precision_gate",
        "literature_precursor_precision_basis", "literature_polarity", "literature_fragments", "precursor_ppm_error",
        "precursor_abs_da", "literature_ms1_match_mode", "literature_ms1_match_value", "literature_ms1_rule_pass",
        "literature_precursor_strict_ppm_pass", "literature_ms2_match_mode", "literature_ms2_match_value",
        "literature_custom_threshold_screening_only", "matched_fragments", "shared_fragment_count", "literature_fragment_count",
        "fragment_coverage", "required_fragment_matches", "adaptive_fragment_rule_pass", "fragment_evidence_level", "name_similarity", "candidate_name_relation", "literature_evidence_score", "literature_match_status",
        "source_id", "source_type", "distribution_scope", "bundled_distribution_allowed",
        "doi", "doi_url", "title", "journal", "year", "pmcid", "fulltext_url",
        "table_id", "table_label", "table_row_index", "source_location", "license", "license_url",
        "commercial_use_allowed", "xml_sha256", "extraction_status", "evidence_use",
        "chemical_evidence_extracted", "identity_use",
    ]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.out_dir / "feature_literature_ms_matches.csv"
    write_csv(output_path, output, fields)
    summary = {
        "schema_version": 4,
        "status": "complete_feature_literature_ms_matching",
        "feature_count": len(features),
        "literature_evidence_rows": len(evidence_rows),
        "input_literature_evidence_rows": len(input_evidence_rows),
        "excluded_unreviewed_literature_rows": len(excluded_review_rows),
        "literature_screening_policy": "source_checked_only",
        "candidate_filter": "precursor_mass_index" if args.ms1_match_mode == "ppm" else "exhaustive_custom_mode",
        "evaluated_evidence_pairs": evaluated_evidence_pairs,
        "literature_catalog_rows": len(catalog),
        "matched_feature_count": len(matched_features),
        "strong_matched_feature_count": len(strong_matched_features),
        "partial_matched_feature_count": len(partial_matched_features - strong_matched_features),
        "match_rows": len(output),
        "minimum_shared_fragments": max(1, args.min_shared_fragments),
        "strong_minimum_shared_fragments": 2,
        "strong_minimum_fragment_coverage": strong_min_fragment_coverage,
        "ms1_match_mode": args.ms1_match_mode,
        "ms1_match_value": args.precursor_ppm if args.ms1_match_mode == "ppm" else args.ms1_decimal_places if args.ms1_match_mode == "decimal_places" else 3,
        "ms2_match_mode": args.ms2_match_mode,
        "ms2_match_value": args.fragment_tolerance_da if args.ms2_match_mode == "da" else args.ms2_decimal_places if args.ms2_match_mode == "decimal_places" else 3,
        "custom_threshold_screening_only": args.ms1_match_mode != "ppm" or args.ms2_match_mode != "da",
        "strict_precursor_ppm_threshold": float(args.precursor_ppm),
        "strict_precursor_match_rows": sum(
            1 for row in output if row["literature_precursor_strict_ppm_pass"] == "true"
        ),
        "floor_rescue_review_rows": status_counts["literature_ms1_floor_rescue_review"],
        "custom_threshold_screening_rows": status_counts["custom_threshold_literature_screening_only"],
        "missing_strict_same_peak_features_excluded": missing_strict_same_peak_features,
        "precursor_only_candidates_excluded": precursor_only_candidates_excluded,
        "status_counts": dict(status_counts),
        "literature_evidence_precision_class_counts": dict(evidence_precision_counts),
        "match_precision_class_counts": dict(match_precision_counts),
        "match_precision_gate_counts": dict(precision_gate_counts),
        "precision_review_match_rows": precision_gate_counts["review_only"],
        "precision_strong_partial_allowed_match_rows": precision_gate_counts["strong_partial_allowed"],
        "output": str(output_path),
        "hard_statement": (
            "Literature matches support a candidate only after the current chromatographic peak has a strict "
            "same-peak MS1-MS2 link and the literature precursor passes the strict ppm threshold, "
            "with matching polarity and fragments. Absolute-Da floor rescues remain review-only. "
            "User-selected decimal-place or leading-three matching remains screening-only and cannot become "
            "a strong literature match or a confirmed identity. "
            "Only explicitly high-precision literature precursors can retain strong or partial match status; "
            "medium, low, and unknown precision remain review-only. Literature never confirms exact identity "
            "or resolves isomers without standards."
        ),
    }
    summary_path = args.out_dir / "feature_literature_ms_match_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


