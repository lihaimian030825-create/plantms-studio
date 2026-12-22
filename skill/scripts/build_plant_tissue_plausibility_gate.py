#!/usr/bin/env python
"""Score whether LC-MS/MS candidate names are plausible for the routed plant and tissue."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "feature_id",
        "rt_min",
        "mz",
        "candidate_name",
        "candidate_class",
        "current_bucket",
        "plant_prefix",
        "plant_part",
        "polarity",
        "plausibility_score",
        "plausibility_status",
        "support_reasons",
        "risk_reasons",
        "recommended_action",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def ppm_error(observed: float, expected: float) -> float:
    if not observed or not expected:
        return math.inf
    return (observed - expected) / expected * 1_000_000


def get_float(row: dict[str, str], key: str) -> float:
    try:
        return float(row.get(key, "") or "nan")
    except ValueError:
        return math.nan


def current_bucket(row: dict[str, str]) -> str:
    for key in ("peakview_adjusted_bucket", "final_bucket", "latest_skill_bucket"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def candidate_name(row: dict[str, str]) -> str:
    for key in ("conservative_identification", "tentative_identification", "target_compound", "library_compound", "rule_annotation"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return ""


def class_text(row: dict[str, str]) -> str:
    values = [
        row.get("rule_class", ""),
        row.get("name_evidence_note", ""),
        row.get("rule_annotation", ""),
        row.get("target_diagnostic_hits", ""),
    ]
    return " ".join(value for value in values if value)


def priority_keywords(route: dict[str, Any]) -> dict[str, list[str]]:
    part = route.get("parsed_plant_part") or route.get("sample_matrix") or ""
    plant = route.get("parsed_plant_prefix") or ""
    base = {
        "fruit": [
            "organic acid",
            "phenolic acid",
            "flavonoid",
            "flavonol",
            "flavonol glycoside",
            "flavanol",
            "procyanidin",
            "proanthocyanidin",
            "anthocyanin",
            "cyanidin",
            "delphinidin",
            "pelargonidin",
            "quercetin",
            "kaempferol",
            "isorhamnetin",
            "caffeoylquinic",
            "chlorogenic",
            "malic acid",
            "citric acid",
        ],
        "leaf": ["chlorophyll", "pheophytin", "lipid", "wax", "flavonoid", "phenolic acid", "terpenoid"],
        "stem": ["lignan", "lignin", "phenolic acid", "tannin", "terpenoid", "flavonoid"],
        "root": ["lignan", "saponin", "terpenoid", "defense metabolite", "phenolic"],
        "seed": ["lipid", "fatty acid", "tannin", "storage", "phenolic"],
    }
    keywords = list(base.get(part, []))
    if plant == "seabuckthorn" and part == "fruit":
        keywords.extend(["sea buckthorn", "hippophae", "isorhamnetin", "quercetin", "kaempferol"])
    return {"priority": sorted(set(keywords))}


def suspicious_keywords(route: dict[str, Any]) -> list[str]:
    words = [
        "hydrochloride",
        "chloride salt",
        "drug",
        "pharmaceutical",
        "synthetic",
        "xylidine",
        "quinoline",
        "pesticide",
        "herbicide",
        "plasticizer",
        "detergent",
    ]
    if route.get("parsed_flower_state") == "nonflower":
        words.extend(["petal", "floral scent", "flower specific"])
    return words


def has_peak_support(row: dict[str, str]) -> bool:
    text = " ".join(
        [
            row.get("peak_evidence_status", ""),
            row.get("local_peak_status", ""),
            row.get("peakview_surrogate_decision", ""),
            row.get("peakview_review_status", ""),
        ]
    ).lower()
    return "pass" in text or "reviewed" in text


def literature_support(
    row: dict[str, str],
    text: str,
    literature_rows: list[dict[str, str]],
    route: dict[str, Any],
    max_ppm: float,
) -> list[str]:
    mz = get_float(row, "mz")
    packages = set(route.get("plant_rule_packages") or [])
    part = route.get("parsed_plant_part") or route.get("sample_matrix") or ""
    polarity = route.get("polarity_from_raw") or route.get("parsed_polarity") or ""
    hits: list[str] = []
    for lit in literature_rows:
        if packages and lit.get("plant_rule_package") not in packages:
            continue
        lit_part = lit.get("plant_part", "")
        if part and lit_part and part not in lit_part.split("|"):
            continue
        ion_mode = lit.get("ion_mode", "")
        if polarity and ion_mode and polarity.upper() != ion_mode.upper():
            continue
        lit_text = norm(" ".join([lit.get("conservative_name", ""), lit.get("possible_exact_name", ""), lit.get("compound_class", "")]))
        name_hit = bool(lit_text and any(token and token in text for token in lit_text.split() if len(token) >= 6))
        mass_hit = False
        try:
            expected = float(lit.get("precursor_mz", "") or "nan")
            mass_hit = abs(ppm_error(mz, expected)) <= max_ppm
        except ValueError:
            pass
        if name_hit or mass_hit:
            hits.append(lit.get("source_id") or lit.get("conservative_name") or "literature_target")
    return sorted(set(hits))[:5]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build plant/tissue plausibility gate for LC-MS/MS candidates.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--route", required=True, type=Path)
    parser.add_argument("--literature-targets", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-ppm", type=float, default=10.0)
    args = parser.parse_args()

    route = read_json(args.route)
    candidates = read_csv(args.candidates)
    literature_rows = read_csv(args.literature_targets)
    priority = priority_keywords(route)["priority"]
    suspicious = suspicious_keywords(route)
    plant = route.get("parsed_plant_prefix", "")
    part = route.get("parsed_plant_part") or route.get("sample_matrix") or ""
    polarity = route.get("polarity_from_raw") or route.get("parsed_polarity") or ""

    rows: list[dict[str, Any]] = []
    for row in candidates:
        name = candidate_name(row)
        cls = class_text(row)
        text = norm(f"{name} {cls}")
        if not name and current_bucket(row) == "unknown_or_internal_feature":
            continue
        support: list[str] = []
        risk: list[str] = []
        score = 0

        lit_hits = literature_support(row, text, literature_rows, route, args.max_ppm)
        if lit_hits:
            score += 35
            support.append("plant_literature_target:" + "|".join(lit_hits))
        priority_hits = [kw for kw in priority if norm(kw) and norm(kw) in text]
        if priority_hits:
            score += 25
            support.append("route_priority_class:" + "|".join(priority_hits[:4]))
        if row.get("target_backsearch_call"):
            score += 15
            support.append("target_backsearch_present")
        if row.get("library_compound") or row.get("library_cosine"):
            score += 10
            support.append("library_or_public_match_present")
        if row.get("rule_class") or row.get("rule_annotation"):
            score += 10
            support.append("rule_annotation_present")
        anthocyanin_tokens = ["cyanidin", "delphinidin", "peonidin", "pelargonidin", "petunidin", "malvidin", "anthocyanin"]
        if (
            route.get("parsed_plant_part") == "fruit"
            and (route.get("polarity_from_raw") or route.get("parsed_polarity") or "").upper() == "POS"
            and any(token in text for token in anthocyanin_tokens)
        ):
            score += 20
            support.append("fruit_pos_anthocyanin_family_plausible")
            if has_peak_support(row):
                score += 10
                support.append("independent_peak_support_for_pos_anthocyanin")

        suspicious_hits = [kw for kw in suspicious if norm(kw) in text]
        if suspicious_hits:
            score -= 30
            risk.append("suspicious_for_route:" + "|".join(suspicious_hits[:4]))
        if (
            "anthocyanin" in text
            and "anthocyanins_pos_without_independent_support" in route.get("downweighted_rule_packages", [])
            and not has_peak_support(row)
        ):
            risk.append("anthocyanin_requires_independent_pos_dad_or_fragment_support")
            score -= 5
        if current_bucket(row) == "unknown_or_internal_feature":
            score -= 20
            risk.append("unknown_or_internal_feature_bucket")

        score = max(0, min(100, score))
        if score >= 70:
            status = "strong_route_plausibility"
            action = "allow_tentative_if_raw_peak_ms2_gates_pass"
        elif score >= 45:
            status = "moderate_route_plausibility"
            action = "keep_tentative_or_review"
        elif score >= 25:
            status = "weak_route_plausibility"
            action = "supplementary_review_unless_strong_raw_evidence"
        else:
            status = "low_route_plausibility"
            action = "do_not_promote_without_literature_or_standard"

        rows.append(
            {
                "feature_id": row.get("feature_id", ""),
                "rt_min": row.get("rt_min", ""),
                "mz": row.get("mz", ""),
                "candidate_name": name,
                "candidate_class": cls,
                "current_bucket": current_bucket(row),
                "plant_prefix": plant,
                "plant_part": part,
                "polarity": polarity,
                "plausibility_score": score,
                "plausibility_status": status,
                "support_reasons": ";".join(support),
                "risk_reasons": ";".join(risk),
                "recommended_action": action,
            }
        )

    summary = {
        "route": {"plant": plant, "part": part, "polarity": polarity, "packages": route.get("plant_rule_packages", [])},
        "rows": len(rows),
        "status_counts": {},
        "rule": "Use this as plausibility support/demotion only. It cannot identify a compound without raw MS evidence.",
    }
    for row in rows:
        status = row["plausibility_status"]
        summary["status_counts"][status] = summary["status_counts"].get(status, 0) + 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "plant_tissue_plausibility_gate.csv", rows)
    (args.out_dir / "plant_tissue_plausibility_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
