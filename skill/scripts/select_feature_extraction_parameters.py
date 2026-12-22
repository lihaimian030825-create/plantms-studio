#!/usr/bin/env python
"""Select conservative Step 4 feature-extraction parameters from the analysis route."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def norm(value: Any) -> str:
    return str(value or "").strip().lower()


def route_value(route: dict[str, Any], names: list[str]) -> str:
    for name in names:
        value = route.get(name)
        if value not in (None, "", []):
            if isinstance(value, list):
                return norm(value[0] if value else "")
            return norm(value)
    return ""


def polarity_value(route: dict[str, Any]) -> str:
    value = route_value(route, ["polarity_from_raw", "polarity", "polarity_expected"])
    if "neg" in value:
        return "NEG"
    if "pos" in value:
        return "POS"
    if "mixed" in value:
        return "MIXED"
    return "AUTO"


def matrix_candidates(route: dict[str, Any]) -> list[str]:
    sample_matrix = route_value(route, ["sample_matrix", "matrix", "fruit_or_matrix"])
    tissue = route_value(route, ["tissue_type", "plant_part"])
    flower_state = route_value(route, ["flower_state"])
    candidates: list[str] = []
    if sample_matrix:
        candidates.append(sample_matrix)
    if tissue:
        candidates.append(tissue)
    if "flower" in tissue:
        candidates.append("flower")
    if "fruit" in tissue or "berry" in tissue:
        candidates.append("fruit")
    if "leaf" in tissue:
        candidates.append("leaf")
    if flower_state == "nonflower":
        candidates.append("nonflower_broad")
    candidates.append("unknown")
    return candidates


def score_template(row: dict[str, str], route: dict[str, Any]) -> int:
    score = 0
    polarity = polarity_value(route)
    matrices = matrix_candidates(route)
    tissue = route_value(route, ["tissue_type", "plant_part"])
    flower_state = route_value(route, ["flower_state"])

    row_matrix = norm(row.get("sample_matrix"))
    row_tissue = norm(row.get("tissue_type"))
    row_flower_state = norm(row.get("flower_state"))
    row_polarity = str(row.get("polarity", "")).strip().upper()

    if row_matrix in matrices:
        score += 4
    if row_tissue and tissue and row_tissue == tissue:
        score += 3
    if row_flower_state and flower_state and row_flower_state == flower_state:
        score += 2
    if row_polarity == polarity:
        score += 4
    elif row_polarity == "AUTO" or polarity == "MIXED":
        score += 1
    return score


def select_template(templates: list[dict[str, str]], route: dict[str, Any]) -> tuple[dict[str, str] | None, str]:
    if not route:
        return None, "missing_analysis_route"
    if route.get("continue_allowed") is False:
        return None, "route_continue_not_allowed"
    polarity = polarity_value(route)
    if polarity == "AUTO":
        return None, "polarity_unknown"
    scored = sorted(((score_template(row, route), row) for row in templates), key=lambda item: item[0], reverse=True)
    if not scored or scored[0][0] < 4:
        return None, "no_matching_parameter_profile"
    selected = scored[0][1]
    if norm(selected.get("preferred_tool")) == "blocked_until_route_clear":
        return None, "route_too_unclear_for_feature_extraction"
    return selected, "selected"


def main() -> int:
    parser = argparse.ArgumentParser(description="Select Step 4 parameter profile from analysis_route.json.")
    parser.add_argument("--route", required=True, type=Path)
    parser.add_argument(
        "--template",
        default=Path(__file__).resolve().parents[1] / "templates" / "feature_extraction_parameter_template.csv",
        type=Path,
    )
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    route = read_json(args.route)
    templates = read_csv(args.template)
    selected, status = select_template(templates, route)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "route": str(args.route),
        "template": str(args.template),
        "status": status,
        "selected_profile": selected or {},
        "interpretation": {
            "sample_matrix": route_value(route, ["sample_matrix", "matrix", "fruit_or_matrix"]),
            "tissue_type": route_value(route, ["tissue_type", "plant_part"]),
            "flower_state": route_value(route, ["flower_state"]),
            "polarity": polarity_value(route),
        },
        "blocked_claims": [] if selected else ["feature_extraction_parameter_selection"],
    }
    (args.out_dir / "feature_extraction_parameter_selection.json").write_text(
        json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    with (args.out_dir / "feature_extraction_parameter_selection.csv").open("w", newline="", encoding="utf-8") as handle:
        fields = list(selected.keys()) if selected else ["status", "reason"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(selected if selected else {"status": "blocked", "reason": status})
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
