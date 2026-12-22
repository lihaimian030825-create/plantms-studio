from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any


def read_metadata(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def first_present(*values: Any) -> Any:
    for value in values:
        if value not in (None, ""):
            return value
    return None


def as_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def normalize_conversion_audit(audit: dict[str, Any]) -> dict[str, Any]:
    mzml = audit.get("mzml") if isinstance(audit.get("mzml"), dict) else {}
    structured = audit.get("structured_mzml") if isinstance(audit.get("structured_mzml"), dict) else {}
    mgf = audit.get("mgf") if isinstance(audit.get("mgf"), dict) else {}
    evaluation = audit.get("evaluation") if isinstance(audit.get("evaluation"), dict) else {}

    positive = first_present(
        audit.get("positive_scan_count"),
        audit.get("mzml_positive_scan_count"),
        mzml.get("positive_scan_count"),
        structured.get("positive_scan_count"),
    )
    negative = first_present(
        audit.get("negative_scan_count"),
        audit.get("mzml_negative_scan_count"),
        mzml.get("negative_scan_count"),
        structured.get("negative_scan_count"),
    )
    ms1_count = first_present(audit.get("ms1_count"), audit.get("mzml_ms1_count"), mzml.get("ms1_count"), structured.get("ms1_count"))
    ms2_count = first_present(audit.get("ms2_count"), audit.get("mzml_ms2_count"), mzml.get("ms2_count"), structured.get("ms2_count"))
    mgf_ms2_count = first_present(audit.get("mgf_ms2_spectra"), mgf.get("spectra_total"))
    status = str(first_present(audit.get("status"), audit.get("overall_status"), evaluation.get("status")) or "").lower()
    flags = audit.get("flags") or evaluation.get("flags") or []
    if isinstance(flags, str):
        flags = [flag for flag in re.split(r"[;,]\s*", flags) if flag]
    conversion_blocked_claims = audit.get("blocked_claims") or evaluation.get("blocked_claims") or []
    if isinstance(conversion_blocked_claims, str):
        conversion_blocked_claims = [claim for claim in re.split(r"[;,]\s*", conversion_blocked_claims) if claim]

    return {
        "conversion_status": status,
        "raw_qa_grade": first_present(audit.get("raw_qa_grade"), evaluation.get("raw_qa_grade")),
        "conversion_flags": flags,
        "conversion_blocked_claims": conversion_blocked_claims,
        "positive_scan_count": as_int(positive),
        "negative_scan_count": as_int(negative),
        "mzml_ms1_count": as_int(ms1_count),
        "mzml_ms2_count": as_int(ms2_count),
        "mgf_ms2_count": as_int(mgf_ms2_count),
        "mgf_to_mzml_ms2_ratio": first_present(audit.get("mgf_to_mzml_ms2_ratio"), evaluation.get("mgf_to_mzml_ms2_ratio")),
        "mgf_pepmass_to_mzml_precursor_match_ratio": first_present(
            audit.get("mgf_pepmass_to_mzml_precursor_match_ratio"),
            evaluation.get("mgf_pepmass_to_mzml_precursor_match_ratio"),
        ),
        "mzml_rt_min": first_present(audit.get("mzml_rt_min"), mzml.get("rt_min"), structured.get("rt_min")),
        "mzml_rt_max": first_present(audit.get("mzml_rt_max"), mzml.get("rt_max"), structured.get("rt_max")),
        "mzml_parse_error": first_present(audit.get("mzml_parse_error"), mzml.get("parse_error"), structured.get("parse_error")),
        "mgf_parse_error": first_present(audit.get("mgf_parse_error"), mgf.get("parse_error")),
    }


def normalize_feature_processing_plan(plan: dict[str, Any]) -> dict[str, Any]:
    decision = plan.get("decision") if isinstance(plan.get("decision"), dict) else plan
    if not isinstance(decision, dict):
        decision = {}
    blocked_claims = decision.get("blocked_claims") or []
    warnings = decision.get("warnings") or []
    if isinstance(blocked_claims, str):
        blocked_claims = [claim for claim in re.split(r"[;,]\s*", blocked_claims) if claim]
    if isinstance(warnings, str):
        warnings = [warning for warning in re.split(r"[;,]\s*", warnings) if warning]
    return {
        "feature_processing_selected_route": decision.get("selected_route", ""),
        "feature_processing_route_status": decision.get("route_status", ""),
        "feature_processing_strength": decision.get("processing_strength", ""),
        "feature_processing_confidence": decision.get("processing_confidence", ""),
        "selected_feature_table": decision.get("selected_feature_table", ""),
        "feature_processing_warnings": warnings,
        "feature_processing_blocked_claims": blocked_claims,
    }


def derive_readiness(metadata_rows: list[dict[str, str]]) -> dict[str, Any]:
    has_raw_file = False
    has_raw_scan = False
    has_standard = False
    has_blank = False
    has_qc = False
    has_pda_dad = False
    incomplete_rows = 0

    for row in metadata_rows:
        raw_file = str(row.get("raw_file", "")).strip()
        raw_scan_file = str(row.get("raw_scan_file", "")).strip()
        sample_type = str(row.get("sample_type", "")).strip().lower()
        standard_compound = str(row.get("standard_compound", "")).strip()
        blank_group = str(row.get("blank_group", "")).strip()
        qc_group = str(row.get("qc_group", "")).strip()
        pda_dad_file = str(row.get("pda_dad_file", "")).strip()

        if raw_file:
            has_raw_file = True
        if raw_scan_file:
            has_raw_scan = True
        if raw_file and not raw_scan_file:
            incomplete_rows += 1
        if raw_scan_file and not raw_file:
            incomplete_rows += 1

        if sample_type == "standard" or standard_compound:
            has_standard = True
        if sample_type == "blank" or blank_group:
            has_blank = True
        if sample_type == "qc" or qc_group:
            has_qc = True
        if pda_dad_file:
            has_pda_dad = True

    if not metadata_rows:
        raw_pair_status = "unknown"
    elif incomplete_rows > 0 or (has_raw_file ^ has_raw_scan):
        raw_pair_status = "fail"
    else:
        raw_pair_status = "pass"

    support_missing = []
    if not has_standard:
        support_missing.append("standard")
    if not has_blank:
        support_missing.append("blank")
    if not has_qc:
        support_missing.append("qc")
    if not has_pda_dad:
        support_missing.append("pda_dad")

    if not support_missing:
        support_status = "complete"
    elif len(support_missing) == 4:
        support_status = "none"
    else:
        support_status = "partial"

    return {
        "raw_pair_status": raw_pair_status,
        "raw_pair_complete": raw_pair_status == "pass",
        "support_status": support_status,
        "support_missing": support_missing,
        "standard_available": has_standard,
        "blank_available": has_blank,
        "qc_available": has_qc,
        "pda_dad_available": has_pda_dad,
    }


def gather_text(args: argparse.Namespace, metadata_rows: list[dict[str, str]]) -> str:
    parts: list[str] = []
    for row in metadata_rows:
        parts.extend(str(v) for v in row.values())
    parts.extend(
        [
            args.sample_label or "",
            args.raw_file or "",
            args.folder_label or "",
            args.user_sample_description or "",
        ]
    )
    return " ".join(p for p in parts if p).lower()


def detect_filename_conflicts(tokens: list[str], parsed_part: str, parsed_flower_state: str) -> list[str]:
    token_set = set(tokens)
    conflicts: list[str] = []

    part_groups = {
        "flower": {"flower", "floral", "petal"},
        "leaf": {"leaf", "leaves"},
        "fruit": {"fruit", "berry", "berries", "pulp", "peel", "pomace"},
        "root": {"root"},
        "stem_branch": {"stem", "branch", "twig"},
        "seed": {"seed"},
    }
    active_groups = [group for group, aliases in part_groups.items() if token_set.intersection(aliases)]

    if len(active_groups) > 1:
        conflicts.append("multiple_plant_part_signals")

    return conflicts


def check_filename_schema(args: argparse.Namespace) -> dict[str, Any]:
    raw_name = Path(args.raw_file).name if args.raw_file else ""
    # Explicit sample metadata must control routing when vendor filenames are opaque.
    label = (args.sample_label or " ".join([raw_name, args.folder_label or ""])).lower()
    tokens = [Path(t).stem.lower() for t in re.split(r"[_\-\s]+", label) if t]

    polarity_tokens = {"pos", "neg", "positive", "negative", "\u6b63\u79bb\u5b50", "\u8d1f\u79bb\u5b50"}
    flower_state_tokens = {
        "flower", "nonflower", "anthocyanin", "noanthocyanin",
        "\u542b\u82b1\u9752\u7d20", "\u4e0d\u542b\u82b1\u9752\u7d20", "\u6709\u82b1\u9752\u7d20", "\u65e0\u82b1\u9752\u7d20",
    }
    part_aliases = {
        "fruit",
        "leaf",
        "leaves",
        "root",
        "stem",
        "branch",
        "twig",
        "seed",
        "pulp",
        "peel",
        "flower",
        "petal",
        "\u679c\u5b9e",
        "\u679c\u8089",
        "\u679c\u76ae",
        "\u53f6",
        "\u53f6\u7247",
        "\u6839",
        "\u830e",
        "\u679d",
        "\u79cd\u5b50",
        "\u82b1",
        "\u82b1\u74e3",
    }

    parsed_polarity = next((token.upper() for token in tokens if token in polarity_tokens), "")
    state_priority = [
        "nonflower", "noanthocyanin", "\u4e0d\u542b\u82b1\u9752\u7d20", "\u65e0\u82b1\u9752\u7d20",
        "flower", "anthocyanin", "\u542b\u82b1\u9752\u7d20", "\u6709\u82b1\u9752\u7d20",
    ]
    parsed_flower_state = next((token for token in state_priority if token in tokens), "")
    parsed_part = next((token for token in tokens if token in part_aliases), "")
    parsed_prefix = tokens[0] if tokens else ""

    part_map = {
        "berry": "fruit",
        "leaves": "leaf",
        "twig": "stem_branch",
        "branch": "stem_branch",
        "stem": "stem_branch",
        "petal": "flower",
        "pulp": "pulp",
        "peel": "peel",
        "\u679c\u5b9e": "fruit",
        "\u679c\u8089": "pulp",
        "\u679c\u76ae": "peel",
        "\u53f6": "leaf",
        "\u53f6\u7247": "leaf",
        "\u6839": "root",
        "\u830e": "stem_branch",
        "\u679d": "stem_branch",
        "\u79cd\u5b50": "seed",
        "\u82b1": "flower",
        "\u82b1\u74e3": "flower",
    }
    parsed_part_normalized = part_map.get(parsed_part, parsed_part)
    parsed_flower_state = {
        "anthocyanin": "flower",
        "\u542b\u82b1\u9752\u7d20": "flower",
        "\u6709\u82b1\u9752\u7d20": "flower",
        "noanthocyanin": "nonflower",
        "\u4e0d\u542b\u82b1\u9752\u7d20": "nonflower",
        "\u65e0\u82b1\u9752\u7d20": "nonflower",
    }.get(parsed_flower_state, parsed_flower_state)
    parsed_polarity = {
        "POSITIVE": "POS",
        "NEGATIVE": "NEG",
        "\u6b63\u79bb\u5b50": "POS",
        "\u8d1f\u79bb\u5b50": "NEG",
    }.get(parsed_polarity, parsed_polarity)
    conflict_tokens = list(tokens)
    if parsed_flower_state in conflict_tokens:
        conflict_tokens.remove(parsed_flower_state)
    filename_conflicts = detect_filename_conflicts(conflict_tokens, parsed_part_normalized, parsed_flower_state)

    has_polarity = bool(parsed_polarity)
    has_flower_state = bool(parsed_flower_state)
    has_part = bool(parsed_part_normalized)
    has_plant_token = len(tokens) >= 4

    missing = []
    if not has_plant_token:
        missing.append("plant_or_sample_prefix")
    if not has_part:
        missing.append("plant_part")
    if not has_flower_state:
        missing.append("anthocyanin_state")
    if not has_polarity:
        missing.append("polarity")

    if not raw_name:
        status = "not_checked_no_raw_file"
    elif filename_conflicts:
        status = "warning_conflicting_fields"
    elif missing:
        status = "warning_missing_fields"
    else:
        status = "pass"
    return {
        "filename_schema_status": status,
        "filename_schema_missing": missing,
        "filename_schema_conflicts": filename_conflicts,
        "filename_schema_recommended": "plant_part_flowerstate_polarity_sampleid, e.g. seabuckthorn_leaf_nonflower_POS_001.wiff",
        "parsed_plant_prefix": parsed_prefix,
        "parsed_plant_part": parsed_part_normalized,
        "parsed_flower_state": parsed_flower_state,
        "anthocyanin_state": "present" if parsed_flower_state == "flower" else "absent" if parsed_flower_state == "nonflower" else "unknown",
        "parsed_polarity": parsed_polarity,
    }


def infer_plant_rule_packages(filename_schema: dict[str, Any], text: str) -> tuple[list[str], list[str], str]:
    tokens = {Path(t).stem.lower() for t in re.split(r"[_\-\s]+", text) if t}
    prefix = str(filename_schema.get("parsed_plant_prefix") or "").lower()
    tokens.add(prefix)

    package_aliases = {
        "sea_buckthorn_literature_rules": {
            "seabuckthorn",
            "sea_buckthorn",
            "sea-buckthorn",
            "hippophae",
            "hippophae_rhamnoides",
            "shaji",
        },
        "blue_honeysuckle_literature_rules": {
            "bluehoneysuckle",
            "blue_honeysuckle",
            "haskap",
            "lonicera",
            "lonicera_caerulea",
            "lanjingguo",
            "lanjingling",
        },
        "physalis_literature_rules": {
            "physalis",
            "guniang",
            "cape_gooseberry",
            "goldenberry",
            "groundcherry",
            "physalis_peruviana",
            "physalis_pubescens",
            "physalis_alkekengi",
        },
        "mulberry_literature_rules": {
            "mulberry",
            "morus",
            "morus_alba",
            "morus_nigra",
            "sangshen",
        },
        "jaboticaba_literature_rules": {
            "jaboticaba",
            "jabuticaba",
            "plinia",
            "plinia_cauliflora",
            "myrciaria",
            "myrciaria_cauliflora",
            "jiabao",
        },
        "cranberry_literature_rules": {
            "cranberry",
            "vaccinium_macrocarpon",
            "vaccinium",
            "manyuemei",
        },
        "citrus_citron_literature_rules": {
            "citron",
            "citrus",
            "citrus_medica",
            "xiangyuan",
            "fructus_citri",
            "medical_citron",
            "\u9999\u6a7c",
            "\u67b8\u6a7c",
        },
    }

    matched_packages: list[str] = []
    matched_aliases: list[str] = []
    for package, aliases in package_aliases.items():
        hits = sorted(tokens.intersection(aliases))
        if hits:
            matched_packages.append(package)
            matched_aliases.extend(hits)

    if not matched_packages:
        return [], [], "no_plant_specific_package"
    if len(matched_packages) > 1:
        return matched_packages, sorted(set(matched_aliases)), "multiple_plant_specific_packages"
    return matched_packages, sorted(set(matched_aliases)), "plant_prefix_or_text_alias"


def route_from_filename_fields(filename_schema: dict[str, Any]) -> tuple[str, list[str], int, str]:
    if filename_schema["filename_schema_status"] != "pass":
        return "unknown_plant", [], 10, "filename_schema_not_passed"

    part = filename_schema["parsed_plant_part"]
    flower_state = filename_schema["parsed_flower_state"]

    if part == "flower":
        return "flower", ["flower"], 95, "none"
    if part in {"berry", "berries", "pulp", "peel", "pomace"}:
        return "fruit", [part, "fruit", flower_state], 95, "none"
    if part in {"fruit", "leaf", "root", "stem_branch", "seed"}:
        return part, [part, flower_state], 95, "none"
    return "unknown_plant", [], 10, "unknown_part_after_filename_parse"


def score_hits(text: str) -> dict[str, dict[str, Any]]:
    sources = {
        "user": text,
        "sample_text": text,
    }
    rules: dict[str, dict[str, list[str]]] = {
        "flower": {
            "strong": [r"\bfloral tissue\b", r"\bpetal\b", r"\bblossom\b"],
            "weak": [],
        },
        "leaf": {
            "strong": [r"\bleaf\b", r"\bleaves\b"],
            "weak": [],
        },
        "root": {
            "strong": [r"\broot\b"],
            "weak": [],
        },
        "stem_branch": {
            "strong": [r"\bstem\b", r"\bbranch\b", r"\btwig\b"],
            "weak": [],
        },
        "seed": {
            "strong": [r"\bseed\b"],
            "weak": [],
        },
        "fruit": {
            "strong": [r"\bfruit\b", r"\bberry\b", r"\bpulp\b", r"\bpeel\b", r"\bpomace\b"],
            "weak": [],
        },
        "processed_product": {
            "strong": [r"\bjuice\b", r"\bextract\b", r"\bpowder\b"],
            "weak": [],
        },
    }

    hits: dict[str, dict[str, Any]] = {}
    for tissue, spec in rules.items():
        score = 0
        evidence: list[str] = []
        for pattern in spec["strong"]:
            if re.search(pattern, text, flags=re.IGNORECASE):
                score += 2
                evidence.append(pattern)
        for pattern in spec["weak"]:
            if re.search(pattern, text, flags=re.IGNORECASE):
                score += 1
                evidence.append(pattern)
        if score > 0:
            hits[tissue] = {"score": score, "evidence": evidence}
    return hits


def choose_route(hits: dict[str, dict[str, Any]]) -> tuple[str, list[str], int, str]:
    if not hits:
        return "unknown_plant", [], 10, "no_clear_tissue_signal"

    route = max(hits.items(), key=lambda item: item[1]["score"])[0]

    route_score = hits.get(route, {}).get("score", 0)
    second_best = sorted((v["score"] for k, v in hits.items() if k != route), reverse=True)
    route_confidence = min(100, 35 + route_score * 15)
    if second_best and route_score <= second_best[0]:
        route_confidence = min(route_confidence, 60)
    if len(hits) > 1:
        route_confidence = max(20, route_confidence - 10 * (len(hits) - 1))

    conflict = "none"
    if len(hits) > 1:
        conflict = "multiple_tissue_signals"
    return route, list(hits.keys()), route_confidence, conflict


def infer_polarity(audit_summary: dict[str, Any], text: str, filename_schema: dict[str, Any]) -> tuple[str, str, int, list[str]]:
    warnings: list[str] = []
    positive = audit_summary.get("positive_scan_count")
    negative = audit_summary.get("negative_scan_count")

    pos_i = as_int(positive)
    neg_i = as_int(negative)

    if pos_i is not None and neg_i is not None:
        if pos_i > 0 and neg_i == 0:
            polarity = "POS"
            confidence = 100
        elif neg_i > 0 and pos_i == 0:
            polarity = "NEG"
            confidence = 100
        elif pos_i > 0 and neg_i > 0:
            polarity = "MIXED"
            confidence = 75
        else:
            polarity = "unknown"
            confidence = 20
        source = "mzml_scan_metadata"
    else:
        parsed_polarity = filename_schema.get("parsed_polarity", "")
        if parsed_polarity in {"POS", "NEG"}:
            polarity, source, confidence = parsed_polarity, "filename_fields", 80
        else:
            tokens = {Path(t).stem.lower() for t in re.split(r"[_\-\s]+", text) if t}
            pos_name = bool(tokens.intersection({"pos", "positive"}))
            neg_name = bool(tokens.intersection({"neg", "negative"}))
            if pos_name and not neg_name:
                polarity, source, confidence = "POS", "filename_or_text", 60
            elif neg_name and not pos_name:
                polarity, source, confidence = "NEG", "filename_or_text", 60
            elif pos_name and neg_name:
                polarity, source, confidence = "MIXED", "filename_or_text", 45
            else:
                polarity, source, confidence = "unknown", "not_available", 10

    tokens = {Path(t).stem.lower() for t in re.split(r"[_\-\s]+", text) if t}
    if polarity == "POS" and tokens.intersection({"neg", "negative"}):
        warnings.append("filename_metadata_conflict")
        confidence = min(confidence, 70)
    if polarity == "NEG" and tokens.intersection({"pos", "positive"}):
        warnings.append("filename_metadata_conflict")
        confidence = min(confidence, 70)
    return polarity, source, confidence, warnings


def processing_strength(audit_summary: dict[str, Any], args: argparse.Namespace) -> tuple[str, int, list[str]]:
    warnings: list[str] = []
    feature_plan = normalize_feature_processing_plan(read_json(Path(args.feature_processing_plan) if getattr(args, "feature_processing_plan", None) else None))
    if feature_plan.get("feature_processing_strength"):
        warnings.extend(f"feature_processing_warning:{warning}" for warning in feature_plan.get("feature_processing_warnings", []))
        try:
            confidence = int(float(feature_plan.get("feature_processing_confidence") or 0))
        except (TypeError, ValueError):
            confidence = 60
        return str(feature_plan["feature_processing_strength"]), confidence, warnings
    if args.feature_table:
        return "feature_table_route", 100, warnings
    if args.mzml and args.mgf:
        return "mzml_plus_mgf_route", 85, warnings
    if args.mgf:
        warnings.append("mgf_only_final_table_risk")
        return "mgf_screening_only", 55, warnings
    if audit_summary.get("conversion_status") or audit_summary.get("mzml_ms1_count") or audit_summary.get("mzml_ms2_count"):
        status = str(audit_summary.get("conversion_status") or "").lower()
        if "fail" in status:
            return "blocked_conversion", 0, ["conversion_audit_fail"]
        if audit_summary.get("conversion_flags"):
            warnings.extend(f"conversion_flag:{flag}" for flag in audit_summary["conversion_flags"])
        return "mzml_plus_mgf_route", 75, warnings
    return "unknown_processing_route", 40, ["processing_route_unknown"]


def route_for(args: argparse.Namespace) -> dict[str, Any]:
    metadata_rows = read_metadata(Path(args.metadata) if args.metadata else None)
    audit = read_json(Path(args.conversion_audit) if args.conversion_audit else None)
    audit_summary = normalize_conversion_audit(audit)
    feature_plan = normalize_feature_processing_plan(read_json(Path(args.feature_processing_plan) if args.feature_processing_plan else None))
    text = gather_text(args, metadata_rows)
    filename_schema = check_filename_schema(args)
    readiness = derive_readiness(metadata_rows)

    tissue_hits = score_hits(text)
    sample_matrix, hit_names, route_confidence, route_conflict = route_from_filename_fields(filename_schema)
    plant_rule_packages, plant_rule_aliases, plant_rule_basis = infer_plant_rule_packages(filename_schema, text)
    if filename_schema["filename_schema_status"] != "pass":
        sample_matrix, hit_names, route_confidence, route_conflict = choose_route(tissue_hits)
    if filename_schema.get("filename_schema_conflicts"):
        sample_matrix = "unknown_plant"
        hit_names = []
        route_confidence = 5
        route_conflict = "filename_conflict"
    polarity, polarity_source, polarity_confidence, polarity_warnings = infer_polarity(audit_summary, text, filename_schema)
    processing_strength_value, processing_confidence, processing_warnings = processing_strength(audit_summary, args)

    allowed_map = {
        "fruit": ["organic_acids", "phenolic_acids", "flavonoid_glycosides", "flavanols_procyanidins", "anthocyanins_pos_when_supported", "ellagitannins_stilbenes"],
        "flower": ["anthocyanins_pos", "flavonoid_glycosides", "phenolic_acids", "pigments_copigments"],
        "nonflower_broad_plant": ["broad_plant_phenolics", "organic_acids", "flavonoid_glycosides", "tannins", "lipids_or_chlorophyll_review", "terpenoids_alkaloids_review", "contaminant_background_review"],
        "leaf": ["phenolic_acids", "flavonoid_glycosides", "chlorophyll_pheophytin_catabolites", "lipids_waxes", "terpenoids_alkaloids_hormones_review", "contaminant_background_review"],
        "root": ["phenolic_acids", "lignans_lignin_related", "terpenoids_saponins_review", "alkaloids_defense_metabolites_review", "soil_background_review"],
        "stem_branch": ["phenolic_acids", "flavonoid_glycosides", "lignans_lignin_related", "tannins", "terpenoids_review", "contaminant_background_review"],
        "seed": ["lipids_fatty_acids", "phenolics_tannins", "flavonoids", "storage_defense_metabolites_review"],
        "processed_product": ["matrix_declared_compounds", "degradation_products_review", "processing_contaminants_review"],
        "unknown_plant": ["broad_open_discovery", "plant_plausible_public_library", "class_level_until_route_resolved"],
        "nonplant": ["raw_qa_only", "domain_specific_package_required"],
    }
    allowed = allowed_map.get(sample_matrix, allowed_map["unknown_plant"])
    if plant_rule_packages:
        allowed = allowed + plant_rule_packages

    downweighted = []
    if (
        filename_schema.get("parsed_flower_state") == "nonflower"
        or sample_matrix in {"nonflower_broad_plant", "leaf", "root", "stem_branch", "seed", "unknown_plant"}
    ):
        downweighted.append("anthocyanins_pos_without_independent_support")

    blocked_claims: list[str] = []
    blank_qc_available = args.blank_qc_available or readiness["blank_available"] or readiness["qc_available"]
    pda_dad_available = args.pda_dad_available or readiness["pda_dad_available"]
    if not readiness["standard_available"]:
        blocked_claims.extend(["no_standards", "level_1_without_standards"])
    if not blank_qc_available:
        blocked_claims.extend(["background_clean", "reproducibility_filtered"])
    if not pda_dad_available:
        blocked_claims.append("lambda_max_measured")
    if processing_strength_value in {"mgf_screening_only", "unknown_processing_route"}:
        blocked_claims.append("final_paper_grade_table_without_chromatographic_review")
    blocked_claims.extend(audit_summary.get("conversion_blocked_claims") or [])
    blocked_claims.extend(feature_plan.get("feature_processing_blocked_claims") or [])

    filename_ok = filename_schema["filename_schema_status"] in {"pass", "not_checked_no_raw_file"}
    stop_reasons: list[str] = []
    if not filename_ok:
        stop_reasons.append("unclear_filename")
    if filename_schema.get("filename_schema_conflicts"):
        stop_reasons.append("filename_conflict")
    plant_rule_ok = plant_rule_basis != "multiple_plant_specific_packages"
    if readiness["raw_pair_status"] == "fail":
        stop_reasons.append("incomplete_raw_files")
    conversion_status = str(audit_summary.get("conversion_status") or "").lower()
    raw_qa_grade = str(audit_summary.get("raw_qa_grade") or "").lower()
    if processing_strength_value == "blocked_conversion" or conversion_status == "fail" or raw_qa_grade == "raw_qa_fail":
        stop_reasons.append("blocked_conversion")
    if raw_qa_grade == "raw_qa_warning_review_only":
        blocked_claims.append("manuscript_main_without_raw_qa_review")
    if sample_matrix == "nonplant":
        stop_reasons.append("nonplant_domain_requires_separate_skill")
    if plant_rule_basis == "multiple_plant_specific_packages":
        stop_reasons.append("plant_prefix_conflict")

    continue_allowed = filename_ok and plant_rule_ok and readiness["raw_pair_status"] != "fail" and not stop_reasons

    route = {
        **filename_schema,
        "sample_matrix": sample_matrix,
        "route_basis": "filename_fields" if filename_schema["filename_schema_status"] == "pass" else "fallback_text_score",
        "raw_pair_status": readiness["raw_pair_status"],
        "support_status": readiness["support_status"],
        "support_missing": readiness["support_missing"],
        "standard_available": readiness["standard_available"],
        "blank_available": readiness["blank_available"],
        "qc_available": readiness["qc_available"],
        "pda_dad_available": readiness["pda_dad_available"],
        "metadata_confidence": "explicit_or_inferred" if sample_matrix != "unknown_plant" else "unknown",
        "route_confidence": route_confidence,
        "route_conflict": route_conflict,
        "continue_allowed": continue_allowed,
        "stop_reasons": stop_reasons,
        "tissue_hits": hit_names,
        "plant_rule_packages": plant_rule_packages,
        "plant_rule_aliases": plant_rule_aliases,
        "plant_rule_basis": plant_rule_basis,
        "polarity_from_raw": polarity,
        "polarity_source": polarity_source,
        "polarity_confidence": polarity_confidence,
        "mzml_ms1_count": audit_summary.get("mzml_ms1_count"),
        "mzml_ms2_count": audit_summary.get("mzml_ms2_count"),
        "mgf_ms2_count": audit_summary.get("mgf_ms2_count"),
        "mgf_to_mzml_ms2_ratio": audit_summary.get("mgf_to_mzml_ms2_ratio"),
        "mgf_pepmass_to_mzml_precursor_match_ratio": audit_summary.get("mgf_pepmass_to_mzml_precursor_match_ratio"),
        "mzml_rt_min": audit_summary.get("mzml_rt_min"),
        "mzml_rt_max": audit_summary.get("mzml_rt_max"),
        "conversion_status": audit_summary.get("conversion_status"),
        "raw_qa_grade": audit_summary.get("raw_qa_grade"),
        "conversion_flags": audit_summary.get("conversion_flags"),
        "conversion_blocked_claims": audit_summary.get("conversion_blocked_claims"),
        "feature_processing_selected_route": feature_plan.get("feature_processing_selected_route"),
        "feature_processing_route_status": feature_plan.get("feature_processing_route_status"),
        "selected_feature_table": feature_plan.get("selected_feature_table"),
        "feature_processing_warnings": feature_plan.get("feature_processing_warnings"),
        "feature_processing_blocked_claims": feature_plan.get("feature_processing_blocked_claims"),
        "processing_strength": processing_strength_value,
        "processing_confidence": processing_confidence,
        "allowed_rule_packages": allowed,
        "downweighted_rule_packages": downweighted,
        "blocked_claims": sorted(set(blocked_claims)),
        "route_warnings": sorted(
            set(
                polarity_warnings
                + processing_warnings
                + ([f"route_conflict:{route_conflict}"] if route_conflict != "none" else [])
                + ([f"filename_schema:{filename_schema['filename_schema_status']}"] if filename_schema["filename_schema_status"] not in {"pass", "not_checked_no_raw_file"} else [])
                + ([f"plant_rule_basis:{plant_rule_basis}"] if plant_rule_basis == "multiple_plant_specific_packages" else [])
            )
        ),
    }
    return route


def write_markdown(route: dict[str, Any], out: Path) -> None:
    lines = [
        "# Analysis Route",
        "",
        f"- sample_matrix: {route['sample_matrix']}",
        f"- route_basis: {route['route_basis']}",
        f"- filename_schema_status: {route['filename_schema_status']}",
        f"- filename_schema_missing: {', '.join(route['filename_schema_missing']) or 'none'}",
        f"- filename_schema_conflicts: {', '.join(route['filename_schema_conflicts']) or 'none'}",
        f"- parsed_plant_prefix: {route['parsed_plant_prefix']}",
        f"- parsed_plant_part: {route['parsed_plant_part']}",
        f"- parsed_flower_state: {route['parsed_flower_state']}",
        f"- parsed_polarity: {route['parsed_polarity']}",
        f"- raw_pair_status: {route['raw_pair_status']}",
        f"- support_status: {route['support_status']}",
        f"- support_missing: {', '.join(route['support_missing']) or 'none'}",
        f"- standard_available: {route['standard_available']}",
        f"- blank_available: {route['blank_available']}",
        f"- qc_available: {route['qc_available']}",
        f"- pda_dad_available: {route['pda_dad_available']}",
        f"- metadata_confidence: {route['metadata_confidence']}",
        f"- route_confidence: {route['route_confidence']}",
        f"- continue_allowed: {route['continue_allowed']}",
        f"- stop_reasons: {', '.join(route['stop_reasons']) or 'none'}",
        f"- plant_rule_packages: {', '.join(route['plant_rule_packages']) or 'none'}",
        f"- plant_rule_aliases: {', '.join(route['plant_rule_aliases']) or 'none'}",
        f"- plant_rule_basis: {route['plant_rule_basis']}",
        f"- polarity_from_raw: {route['polarity_from_raw']} ({route['polarity_source']})",
        f"- polarity_confidence: {route['polarity_confidence']}",
        f"- mzml_ms1_count: {route['mzml_ms1_count'] if route['mzml_ms1_count'] is not None else 'not_available'}",
        f"- mzml_ms2_count: {route['mzml_ms2_count'] if route['mzml_ms2_count'] is not None else 'not_available'}",
        f"- mgf_ms2_count: {route['mgf_ms2_count'] if route['mgf_ms2_count'] is not None else 'not_available'}",
        f"- mgf_to_mzml_ms2_ratio: {route['mgf_to_mzml_ms2_ratio'] if route['mgf_to_mzml_ms2_ratio'] is not None else 'not_available'}",
        f"- mgf_pepmass_to_mzml_precursor_match_ratio: {route['mgf_pepmass_to_mzml_precursor_match_ratio'] if route['mgf_pepmass_to_mzml_precursor_match_ratio'] is not None else 'not_available'}",
        f"- mzml_rt_range: {route['mzml_rt_min'] if route['mzml_rt_min'] is not None else 'not_available'} to {route['mzml_rt_max'] if route['mzml_rt_max'] is not None else 'not_available'}",
        f"- conversion_status: {route['conversion_status'] or 'not_available'}",
        f"- raw_qa_grade: {route['raw_qa_grade'] or 'not_available'}",
        f"- conversion_flags: {', '.join(route['conversion_flags']) or 'none'}",
        f"- conversion_blocked_claims: {', '.join(route['conversion_blocked_claims']) or 'none'}",
        f"- feature_processing_selected_route: {route['feature_processing_selected_route'] or 'not_available'}",
        f"- feature_processing_route_status: {route['feature_processing_route_status'] or 'not_available'}",
        f"- selected_feature_table: {route['selected_feature_table'] or 'not_available'}",
        f"- feature_processing_warnings: {', '.join(route['feature_processing_warnings']) or 'none'}",
        f"- feature_processing_blocked_claims: {', '.join(route['feature_processing_blocked_claims']) or 'none'}",
        f"- processing_strength: {route['processing_strength']}",
        f"- processing_confidence: {route['processing_confidence']}",
        f"- allowed_rule_packages: {', '.join(route['allowed_rule_packages'])}",
        f"- downweighted_rule_packages: {', '.join(route['downweighted_rule_packages']) or 'none'}",
        f"- blocked_claims: {', '.join(route['blocked_claims'])}",
        f"- route_warnings: {', '.join(route['route_warnings']) or 'none'}",
        "",
        "Plain language:",
        f"This dataset is routed as `{route['sample_matrix']}`. Use the allowed packages first; packages listed as downweighted may support review rows but must not dominate manuscript-main results without independent evidence.",
    ]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Infer LC-MS/MS analysis route before annotation.")
    parser.add_argument("--metadata", help="Optional qualitative metadata CSV.")
    parser.add_argument("--conversion-audit", help="Optional conversion audit JSON with polarity/counts.")
    parser.add_argument("--feature-processing-plan", help="Optional primary_feature_processing_plan.json from Step 4.")
    parser.add_argument("--raw-file", help="Raw file path or name.")
    parser.add_argument("--folder-label", help="Folder/project label.")
    parser.add_argument("--sample-label", help="Sample label.")
    parser.add_argument("--user-sample-description", help="User plain-language sample description.")
    parser.add_argument("--mzml", help="mzML path, if available.")
    parser.add_argument("--mgf", help="MGF path, if available.")
    parser.add_argument("--feature-table", help="Feature table path, if available.")
    parser.add_argument("--blank-qc-available", action="store_true")
    parser.add_argument("--pda-dad-available", action="store_true")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    route = route_for(args)
    (out_dir / "analysis_route.json").write_text(json.dumps(route, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_markdown(route, out_dir / "analysis_route.md")


if __name__ == "__main__":
    main()
