#!/usr/bin/env python
"""Assign conservative candidate identities from current evidence artifacts."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def read_release_policy(path: Path | None) -> dict[str, object]:
    if path is None or not path.exists():
        return {
            "status": "blocked_missing_identity_release_policy",
            "thresholds_frozen": False,
            "exact_name_promotion_enabled": False,
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "status": "blocked_invalid_identity_release_policy",
            "thresholds_frozen": False,
            "exact_name_promotion_enabled": False,
        }
    return payload if isinstance(payload, dict) else {
        "status": "blocked_invalid_identity_release_policy",
        "thresholds_frozen": False,
        "exact_name_promotion_enabled": False,
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def to_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).strip().split()[0])
    except ValueError:
        return None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def parse_float_list(value: str | None) -> list[float]:
    if not value:
        return []
    out: list[float] = []
    for token in re.split(r"[;,\s]+", value):
        if not token:
            continue
        text = token.split(":", 1)[0]
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        number = float(match.group(0)) if match else None
        if number is not None:
            out.append(number)
    return out


def extract_fragments(row: dict[str, str]) -> list[float]:
    return parse_float_list(
        row.get("top_ms2_fragments")
        or row.get("top3_ms2_fragments")
        or row.get("diagnostic_fragment_hits")
        or row.get("fragments")
        or ""
    )


def target_polarity_ok(target: dict[str, str], polarity: str) -> bool:
    target_mode = (target.get("ion_mode") or target.get("polarity") or "").upper()
    return not target_mode or polarity.upper() in target_mode


def target_display_name(target: dict[str, str]) -> str:
    layer = (target.get("target_source_layer") or target.get("knowledge_category") or "").lower()
    is_historical = any(token in layer for token in ["historical", "manual", "senior", "screenshot"])
    if is_historical and (target.get("compound") or target.get("name")):
        return target.get("compound") or target.get("name") or ""
    return (
        target.get("conservative_name")
        or target.get("compound_or_family")
        or target.get("compound")
        or target.get("possible_exact_name")
        or target.get("name")
        or ""
    )


def find_best_target(row: dict[str, str], targets: list[dict[str, str]], polarity: str, ppm: float, abs_da: float, frag_tol: float) -> dict[str, str]:
    observed = to_float(row.get("precursor_mz") or row.get("mz") or row.get("target_mz"))
    if observed is None:
        return {}
    fragments = extract_fragments(row)
    best: dict[str, str] = {}
    best_score = -math.inf
    for target in targets:
        if not target_polarity_ok(target, polarity):
            continue
        expected = to_float(target.get("precursor_mz") or target.get("target_mz") or target.get("mz"))
        if expected is None:
            continue
        abs_delta = observed - expected
        ppm_delta = ppm_error(observed, expected)
        if abs(ppm_delta) > ppm and abs(abs_delta) > abs_da:
            continue
        diagnostic = parse_float_list(
            target.get("target_diagnostic_fragments")
            or target.get("diagnostic_ms2")
            or target.get("diagnostic_fragments")
            or target.get("expected_fragments")
            or target.get("fragments")
        )
        hits = [frag for frag in diagnostic if any(abs(observed_frag - frag) <= frag_tol for observed_frag in fragments)]
        score = 100.0 - min(abs(ppm_delta), 100.0) + len(hits) * 20.0 - abs(abs_delta)
        if len(hits) >= 2:
            match_level = "target_multi_fragment_family_support"
        elif hits:
            match_level = "target_single_fragment_class_support"
        else:
            match_level = "target_mz_only_review"
        if score > best_score:
            best_score = score
            best = {
                "target_name": target_display_name(target),
                "target_possible_exact_name": target.get("possible_exact_name") or "",
                "target_source_id": target.get("target_id") or target.get("source_id") or "",
                "target_compound_class": target.get("compound_class") or target.get("compound_or_family") or "",
                "target_ppm_error": f"{ppm_delta:.3f}",
                "target_abs_da": f"{abs_delta:.6f}",
                "target_diagnostic_hits": ";".join(f"{value:.4f}" for value in hits),
                "target_match_level": match_level,
                "target_required_diagnostic_count": str(len(diagnostic)),
                "target_formula_candidate": target.get("formula") or target.get("molecular_formula") or "",
                "target_prior_interpretation": "review_prior_only_not_independent_identity_evidence",
            }
    return best


def index_best_by_feature(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = row.get("feature_id") or row.get("query_feature_id") or row.get("feature") or ""
        if not feature_id:
            continue
        score = to_float(row.get("library_cosine") or row.get("cosine") or row.get("score")) or 0.0
        old_score = to_float((out.get(feature_id) or {}).get("library_cosine") or (out.get(feature_id) or {}).get("cosine") or (out.get(feature_id) or {}).get("score")) or -1.0
        if score > old_score:
            out[feature_id] = row
    return out


def index_all_by_feature(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    """Keep every library alternative so isomer ambiguity is visible to users."""
    out: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        feature_id = row.get("feature_id") or row.get("query_feature_id") or row.get("feature") or ""
        if feature_id:
            out.setdefault(feature_id, []).append(row)
    return out


def library_shortlist(rows: list[dict[str, str]], limit: int = 5) -> tuple[str, str, str]:
    """Return readable alternatives, formula consensus, and an isomer status."""
    ranked: list[tuple[float, int, dict[str, str]]] = []
    formulas: set[str] = set()
    names: list[str] = []
    for row in rows:
        name = (
            row.get("library_conservative_name")
            or row.get("library_compound")
            or row.get("library_raw_name")
            or row.get("name")
            or ""
        ).strip()
        if not name:
            continue
        score = to_float(row.get("library_cosine") or row.get("cosine") or row.get("score")) or 0.0
        shared = int(to_float(row.get("shared_bins") or row.get("shared_peaks") or row.get("shared_fragments")) or 0)
        ranked.append((score, shared, row))
        formula = (row.get("formula") or row.get("molecular_formula") or "").strip()
        if formula:
            formulas.add(formula)
        if name not in names:
            names.append(name)
    ranked.sort(key=lambda item: (-item[0], -item[1], names.index((item[2].get("library_conservative_name") or item[2].get("library_compound") or item[2].get("library_raw_name") or item[2].get("name") or "").strip())))
    shortlist: list[str] = []
    for score, shared, row in ranked[:limit]:
        name = (
            row.get("library_conservative_name")
            or row.get("library_compound")
            or row.get("library_raw_name")
            or row.get("name")
            or ""
        ).strip()
        formula = (row.get("formula") or row.get("molecular_formula") or "?").strip()
        blocked = (row.get("library_exact_name_blocked") or "").strip().lower() in {"yes", "true", "1"}
        suffix = ";isomer_unresolved" if blocked else ""
        shortlist.append(f"{name}|cosine={score:.3f}|shared={shared}|formula={formula}{suffix}")
    if not shortlist:
        return "", "", "no_library_match"
    if len(names) > 1 or any("isomer_unresolved" in item for item in shortlist):
        status = "multiple_library_structures_or_isomer_unresolved"
    else:
        status = "single_library_candidate"
    return "; ".join(shortlist), ";".join(sorted(formulas)), status


def index_pubchem(rows: list[dict[str, str]]) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    by_feature: dict[str, dict[str, str]] = {}
    by_name: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = row.get("feature_id") or row.get("query_feature_id") or row.get("id") or ""
        name = (
            row.get("query_name")
            or row.get("pubchem_query_name")
            or row.get("assigned_conservative_name")
            or row.get("compound")
            or row.get("name")
            or ""
        ).strip().lower()
        if feature_id and feature_id not in by_feature:
            by_feature[feature_id] = row
        if name and name not in by_name:
            by_name[name] = row
    return by_feature, by_name


def first_pubchem_for_row(row: dict[str, str], assigned_name: str, by_feature: dict[str, dict[str, str]], by_name: dict[str, dict[str, str]]) -> dict[str, str]:
    feature_id = row.get("feature_id") or row.get("id") or ""
    if feature_id and feature_id in by_feature:
        return by_feature[feature_id]
    for name in [assigned_name, row.get("refined_compound_name", ""), row.get("initial_annotation", ""), row.get("candidate_annotations", "")]:
        key = str(name or "").strip().lower()
        if key and key in by_name:
            return by_name[key]
    return {}


def score_identity(
    row: dict[str, str],
    target: dict[str, str],
    library: dict[str, str],
    sirius: dict[str, str],
    structure_rule: dict[str, str],
    pubchem: dict[str, str],
    blockers: list[str],
) -> tuple[int, str, str]:
    score = 0
    parts: list[str] = []

    same_peak = row.get("same_peak_status", "")
    if "strict_ms1_ms2_same_peak_pass" in same_peak:
        score += 25
        parts.append("strict_same_peak:+25")
    elif any(token in same_peak for token in ["weak_same_peak_review", "inside_peak", "edge"]):
        score += 10
        parts.append("weak_same_peak:+10")
    elif same_peak:
        score -= 20
        parts.append("same_peak_not_pass:-20")

    peak = row.get("peak_review_status", "") or row.get("peak_evidence_status", "")
    if any(token in peak for token in ["credible", "pass", "present", "usable"]):
        score += 15
        parts.append("peak_evidence:+15")
    elif "no_peak" in peak or "failed" in peak:
        score -= 25
        parts.append("peak_failed:-25")

    if target:
        # A literature/manual target helps recovery and review ordering, but it is
        # not independent identity evidence and must never promote an exact name.
        parts.append("target_review_prior:+0")

    cosine = to_float(library.get("library_cosine") or library.get("cosine") or library.get("score"))
    shared = to_float(
        library.get("shared_bins")
        or library.get("shared_peaks")
        or library.get("matched_peaks")
        or library.get("shared_fragments")
    ) or 0
    if cosine is not None:
        if cosine >= 0.90 and shared >= 5:
            score += 40
            parts.append("strong_experimental_library:+40")
        elif cosine >= 0.75 and shared >= 3:
            score += 20
            parts.append("screening_library:+20")
        else:
            parts.append("weak_library:+0")

    if sirius.get("sirius_formula") or sirius.get("molecularFormula") or sirius.get("formula"):
        score += 12
        parts.append("sirius_formula:+12")
    if sirius.get("sirius_structure") or sirius.get("structure") or sirius.get("CSI:FingerIDScore"):
        score += 8
        parts.append("sirius_structure:+8")
    if sirius.get("sirius_canopus_class") or sirius.get("sirius_canopus_superclass"):
        parts.append("sirius_canopus_class:+0_unfrozen")
    rule_status = structure_rule.get("structure_branch_rule_status", "")
    if rule_status == "multi_evidence_class_or_isomer_support":
        score += 10
        parts.append("independent_multi_evidence_class_rule:+10")
    elif rule_status == "single_evidence_class_support":
        score += 4
        parts.append("independent_single_evidence_class_rule:+4")

    if pubchem.get("pubchem_cid"):
        parts.append("pubchem_entity_resolution:+0")
    if "has_mass_spectrometry" in (pubchem.get("pubchem_ms_status") or ""):
        parts.append("pubchem_ms_page_presence:+0")

    for blocker in blockers:
        if blocker in {"ms1_ms2_not_strict_same_peak", "peak_evidence_failed"}:
            score -= 20
            parts.append(f"{blocker}:-20")
        elif blocker == "no_external_identity_support":
            score -= 15
            parts.append("no_external_identity_support:-15")

    score = max(0, min(100, score))
    critical_identity_blockers = {
        "missing_strong_experimental_library_match",
        "ms1_ms2_not_strict_same_peak",
        "peak_evidence_failed",
        "library_structure_branch_conflict",
        "public_library_exact_name_release_gate_blocked",
    }
    if score >= 75 and not any(item in blockers for item in critical_identity_blockers):
        confidence = "high_tentative_annotation"
    elif score >= 50:
        confidence = "medium_review_annotation"
    elif score >= 25:
        confidence = "low_family_or_review_candidate"
    else:
        confidence = "insufficient_identity_evidence"
    return score, ";".join(parts), confidence


def library_strength(library: dict[str, str]) -> tuple[str, float, int]:
    cosine = to_float(library.get("library_cosine") or library.get("cosine") or library.get("score")) or 0.0
    shared = int(to_float(
        library.get("shared_bins")
        or library.get("shared_peaks")
        or library.get("matched_peaks")
        or library.get("shared_fragments")
    ) or 0)
    margin = to_float(library.get("target_decoy_margin"))
    decoy_pass = margin is None or margin >= 0.05
    exact_blocked = library.get("library_exact_name_blocked", "").lower() == "yes"
    if cosine >= 0.90 and shared >= 5 and decoy_pass and exact_blocked:
        return "strong_library_isomer_unresolved", cosine, shared
    if cosine >= 0.90 and shared >= 5 and decoy_pass:
        return "strong_experimental_library_match", cosine, shared
    if cosine >= 0.75 and shared >= 3:
        return "screening_experimental_library_match", cosine, shared
    if library:
        return "weak_experimental_library_match", cosine, shared
    return "not_available", cosine, shared


def structure_candidate(sirius: dict[str, str]) -> tuple[str, str]:
    name = (
        sirius.get("sirius_structure")
        or sirius.get("structure")
        or sirius.get("candidate_name")
        or sirius.get("name")
        or ""
    ).strip()
    formula = (
        sirius.get("sirius_formula")
        or sirius.get("molecularFormula")
        or sirius.get("formula")
        or ""
    ).strip()
    return name, formula


def normalized_name_tokens(value: str) -> set[str]:
    aliases = {
        "cyanidin": "anthocyanin",
        "delphinidin": "anthocyanin",
        "pelargonidin": "anthocyanin",
        "peonidin": "anthocyanin",
        "petunidin": "anthocyanin",
        "malvidin": "anthocyanin",
        "quercetin": "flavonoid",
        "kaempferol": "flavonoid",
        "myricetin": "flavonoid",
        "isorhamnetin": "flavonoid",
        "luteolin": "flavonoid",
    }
    tokens = {token for token in re.sub(r"[^a-z0-9]+", " ", value.lower()).split() if len(token) >= 4}
    tokens.update(aliases[token] for token in list(tokens) if token in aliases)
    return tokens


def branch_agreement(library_name: str, structure_name: str) -> str:
    if not library_name or not structure_name:
        return "not_comparable"
    library_tokens = normalized_name_tokens(library_name)
    structure_tokens = normalized_name_tokens(structure_name)
    return "agree" if library_tokens & structure_tokens else "conflict"


def assign_identity(
    master_rows: list[dict[str, str]],
    targets: list[dict[str, str]],
    library_rows: list[dict[str, str]],
    sirius_rows: list[dict[str, str]],
    pubchem_rows: list[dict[str, str]],
    structure_rows: list[dict[str, str]],
    polarity: str,
    ppm: float,
    abs_da: float,
    frag_tol: float,
    release_policy: dict[str, object] | None = None,
) -> list[dict[str, str]]:
    policy = release_policy or {"status": "not_supplied_internal_call", "exact_name_promotion_enabled": True, "thresholds_frozen": True}
    exact_name_promotion_enabled = bool(policy.get("exact_name_promotion_enabled")) and bool(policy.get("thresholds_frozen"))
    library_by_feature = index_best_by_feature(library_rows)
    library_all_by_feature = index_all_by_feature(library_rows)
    sirius_by_feature = index_best_by_feature(sirius_rows)
    pubchem_by_feature, pubchem_by_name = index_pubchem(pubchem_rows)
    structure_by_feature = index_best_by_feature(structure_rows)
    out: list[dict[str, str]] = []
    for row in master_rows:
        feature_id = row.get("feature_id") or row.get("id") or ""
        target = find_best_target(row, targets, polarity, ppm, abs_da, frag_tol)
        library = library_by_feature.get(feature_id, {})
        library_alternatives = library_all_by_feature.get(feature_id, [])
        library_candidate_shortlist, library_formula_consensus, library_isomer_status = library_shortlist(library_alternatives)
        sirius = sirius_by_feature.get(feature_id, {})
        structure_rule = structure_by_feature.get(feature_id, {})
        same_peak = row.get("same_peak_status", "")
        peak = row.get("peak_review_status", "")
        library_name = (
            library.get("library_match_name")
            or library.get("library_compound")
            or library.get("name")
            or row.get("library_match_name")
            or ""
        )
        library_cosine = library.get("library_cosine") or library.get("cosine") or row.get("library_cosine") or ""
        sirius_name, sirius_formula = structure_candidate(sirius)
        sirius_class = (
            sirius.get("sirius_canopus_class")
            or sirius.get("sirius_canopus_superclass")
            or sirius.get("sirius_classyfire_subclass")
            or sirius.get("sirius_classyfire_class")
            or ""
        ).strip()
        if not sirius_formula:
            sirius_formula = row.get("sirius_formula") or ""
        library_status, library_score, library_shared = library_strength(library)

        assigned_name = "unknown feature"
        name_level = "unknown_feature"
        decision_source = "unknown"
        exact_name_allowed = "no"
        evidence: list[str] = []
        blockers: list[str] = []
        if target:
            evidence.append("target_review_prior")
            match_level = target.get("target_match_level", "")
            if match_level == "target_multi_fragment_family_support":
                assigned_name = target.get("target_compound_class") or "target-supported compound family"
                name_level = "family_or_isomer_target_supported"
                decision_source = "diagnostic_family_rule"
            elif match_level == "target_single_fragment_class_support":
                assigned_name = target.get("target_compound_class") or "target-supported compound class"
                name_level = "class_only_single_fragment"
                decision_source = "single_fragment_class_rule"
                blockers.append("single_fragment_cannot_support_exact_name")
            else:
                name_level = "target_mz_only_review"
                decision_source = "target_review_only"
                blockers.append("target_mz_only_not_identity_evidence")
        rule_candidate = structure_rule.get("structure_branch_candidate_class", "").strip()
        rule_status = structure_rule.get("structure_branch_rule_status", "")
        if rule_candidate and rule_status in {"multi_evidence_class_or_isomer_support", "single_evidence_class_support"}:
            assigned_name = rule_candidate
            name_level = "independent_class_or_isomer_candidate"
            decision_source = "independent_fragment_structure_rules"
            evidence.append("independent_fragment_structure_rules")
        if library_name:
            evidence.append("public_library_candidate")
            if library_status == "strong_library_isomer_unresolved":
                assigned_name = library.get("library_conservative_name") or library.get("library_isomer_ambiguity") or f"{library_name} / isomer"
                name_level = "experimental_library_family_or_isomer_candidate"
                decision_source = "experimental_msms_library_isomer_unresolved"
                blockers.append("library_ms2_cannot_resolve_isomer")
            elif library_status == "strong_experimental_library_match":
                if exact_name_promotion_enabled:
                    assigned_name = library_name
                    name_level = "tentative_experimental_library_candidate"
                    decision_source = "experimental_msms_library"
                    exact_name_allowed = "tentative_only"
                else:
                    formula = (library.get("formula") or sirius_formula or "formula unresolved").strip()
                    assigned_name = f"{formula} experimental MS/MS structure candidate"
                    name_level = "experimental_library_screening_candidate_exact_name_withheld"
                    decision_source = "experimental_msms_library_release_gated"
                    blockers.append("public_library_exact_name_release_gate_blocked")
            elif decision_source in {"unknown", "target_review_only"}:
                assigned_name = library_name
                name_level = "library_screening_candidate"
                decision_source = "screening_experimental_library"
                blockers.append("experimental_library_match_not_strong")
        if sirius_formula:
            evidence.append("sirius_formula_candidate")
        if sirius_name:
            evidence.append("in_silico_structure_candidate")
            if decision_source in {"unknown", "target_review_only"}:
                assigned_name = sirius_name
                name_level = "in_silico_structure_candidate"
                decision_source = "in_silico_structure"
                blockers.append("in_silico_structure_requires_experimental_support")
        elif sirius_class:
            evidence.append("in_silico_class_candidate")
            if decision_source in {"unknown", "target_review_only"}:
                assigned_name = f"{sirius_class} candidate"
                name_level = "in_silico_class_candidate"
                decision_source = "in_silico_class"
                blockers.append("in_silico_class_requires_experimental_support")
        structure_comparison_name = sirius_name or rule_candidate
        agreement = branch_agreement(library_name, structure_comparison_name)
        if agreement == "conflict":
                blockers.append("library_structure_branch_conflict")
                exact_name_allowed = "no"
                name_level = "conflicting_structure_candidates"
        if "strict_ms1_ms2_same_peak_pass" not in same_peak:
            blockers.append("ms1_ms2_not_strict_same_peak")
        if peak and "no_peak" in peak:
            blockers.append("peak_evidence_failed")
        if not library_name and not sirius_formula and not sirius_name and not sirius_class and not rule_candidate:
            blockers.append("no_external_identity_support")
        if library_status != "strong_experimental_library_match":
            blockers.append("missing_strong_experimental_library_match")
        pubchem = first_pubchem_for_row(row, assigned_name, pubchem_by_feature, pubchem_by_name)
        evidence_score, evidence_score_components, evidence_confidence = score_identity(
            row, target, library, sirius, structure_rule, pubchem, blockers
        )

        if "library_structure_branch_conflict" in blockers:
            name_trust_status = "blocked_conflicting_identity_branches"
        elif "ms1_ms2_not_strict_same_peak" in blockers:
            name_trust_status = "blocked_ms1_ms2_same_peak"
        elif library_isomer_status == "multiple_library_structures_or_isomer_unresolved":
            name_trust_status = "candidate_shortlist_isomer_unresolved"
        elif library_status == "strong_experimental_library_match" and exact_name_allowed == "tentative_only":
            name_trust_status = "tentative_experimental_library_name"
        elif library_candidate_shortlist:
            name_trust_status = "candidate_shortlist_needs_orthogonal_evidence"
        else:
            name_trust_status = "no_named_candidate_support"

        independent_identity = decision_source in {
            "experimental_msms_library",
            "experimental_msms_library_isomer_unresolved",
            "screening_experimental_library",
            "in_silico_structure",
            "in_silico_class",
            "independent_fragment_structure_rules",
        }
        evidence_text = "|".join(evidence) if evidence else "none"
        blocker_text = "|".join(blockers) if blockers else "none"
        out_row = dict(row)
        out_row.update(target)
        out_row.update(
            {
                "assigned_conservative_name": assigned_name,
                "assigned_name_level": name_level,
                "identity_decision_source": decision_source,
                "identity_name_independent_of_target_prior": "yes" if independent_identity else "no",
                "identity_exact_name_allowed": exact_name_allowed,
                "identity_evidence_layers": ";".join(evidence) if evidence else "-",
                "identity_blockers": ";".join(blockers) if blockers else "-",
                "target_review_name": target.get("target_name", ""),
                "library_candidate_name": library_name,
                "library_candidate_shortlist": library_candidate_shortlist,
                "library_candidate_count": str(len(library_alternatives)),
                "library_formula_consensus": library_formula_consensus,
                "library_isomer_status": library_isomer_status,
                "library_candidate_cosine": str(library_cosine),
                "library_branch_status": library_status,
                "library_branch_shared_fragments": str(library_shared),
                "library_branch_score": f"{library_score:.4f}",
                "sirius_formula_candidate": sirius_formula,
                "structure_branch_candidate_name": sirius_name,
                "sirius_canopus_pathway": sirius.get("sirius_canopus_pathway", ""),
                "sirius_canopus_pathway_probability": sirius.get("sirius_canopus_pathway_probability", ""),
                "sirius_canopus_superclass": sirius.get("sirius_canopus_superclass", ""),
                "sirius_canopus_superclass_probability": sirius.get("sirius_canopus_superclass_probability", ""),
                "sirius_canopus_class": sirius.get("sirius_canopus_class", ""),
                "sirius_canopus_class_probability": sirius.get("sirius_canopus_class_probability", ""),
                "sirius_classyfire_superclass": sirius.get("sirius_classyfire_superclass", ""),
                "sirius_classyfire_class": sirius.get("sirius_classyfire_class", ""),
                "sirius_classyfire_subclass": sirius.get("sirius_classyfire_subclass", ""),
                "structure_branch_candidate_class": rule_candidate,
                "structure_branch_rule_status": rule_status,
                "structure_branch_status": "candidate_available" if (sirius_name or sirius_formula or sirius_class or rule_candidate) else "not_available",
                "independent_branch_agreement": agreement,
                "pubchem_cid": pubchem.get("pubchem_cid", ""),
                "pubchem_url": pubchem.get("pubchem_url", ""),
                "pubchem_title": pubchem.get("pubchem_title", ""),
                "pubchem_formula": pubchem.get("pubchem_formula", ""),
                "pubchem_exact_mass": pubchem.get("pubchem_exact_mass", ""),
                "pubchem_ms_status": pubchem.get("pubchem_ms_status", ""),
                "identity_evidence_score": str(evidence_score),
                "identity_evidence_score_components": evidence_score_components,
                "identity_evidence_confidence": evidence_confidence,
                "identity_explanation": (
                    f"source={decision_source};independent_of_target_prior={'yes' if independent_identity else 'no'};"
                    f"evidence={evidence_text};blockers={blocker_text}"
                ),
                "identity_name_trust_status": name_trust_status,
                "identity_release_policy_status": str(policy.get("status", "")),
                "identity_thresholds_frozen": "yes" if bool(policy.get("thresholds_frozen")) else "no",
                "public_library_exact_name_promotion_enabled": "yes" if exact_name_promotion_enabled else "no",
            }
        )
        out.append(out_row)
    return out


def summarize(rows: list[dict[str, str]], release_policy: dict[str, object] | None = None) -> dict[str, object]:
    counts: dict[str, int] = {}
    confidence_counts: dict[str, int] = {}
    for row in rows:
        key = row.get("assigned_name_level", "missing")
        counts[key] = counts.get(key, 0) + 1
        confidence = row.get("identity_evidence_confidence", "missing")
        confidence_counts[confidence] = confidence_counts.get(confidence, 0) + 1
    return {
        "input_rows": len(rows),
        "assigned_name_level_counts": counts,
        "identity_evidence_confidence_counts": confidence_counts,
        "confirmed_level1_rows": 0,
        "identity_release_policy_status": str((release_policy or {}).get("status", "not_supplied")),
        "thresholds_frozen": bool((release_policy or {}).get("thresholds_frozen", False)),
        "public_library_exact_name_promotion_enabled": bool((release_policy or {}).get("exact_name_promotion_enabled", False)) and bool((release_policy or {}).get("thresholds_frozen", False)),
        "hard_statement": "This script assigns conservative candidate identities only; standards are required for confirmed Level 1 identity.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--library-matches", type=Path)
    parser.add_argument("--sirius-formulas", type=Path)
    parser.add_argument("--pubchem-candidates", type=Path)
    parser.add_argument("--structure-branch", type=Path)
    parser.add_argument("--polarity", choices=["POS", "NEG"], required=True)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--abs-da", type=float, default=0.01)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.05)
    parser.add_argument(
        "--identity-release-policy",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "resources" / "identity_release_policy_v1.json",
    )
    args = parser.parse_args()
    release_policy = read_release_policy(args.identity_release_policy)
    rows = assign_identity(
        read_csv(args.master),
        read_csv(args.targets),
        read_csv(args.library_matches),
        read_csv(args.sirius_formulas),
        read_csv(args.pubchem_candidates),
        read_csv(args.structure_branch),
        args.polarity,
        args.ppm,
        args.abs_da,
        args.fragment_tolerance_da,
        release_policy,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "putative_identity_table.csv", rows)
    (args.out_dir / "candidate_identity_summary.json").write_text(json.dumps(summarize(rows, release_policy), indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
