from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def split_multi(value: str) -> set[str]:
    return {item.strip() for item in str(value or "").split("|") if item.strip()}


def row_matches_route(row: dict[str, str], route: dict[str, Any]) -> bool:
    packages = set(route.get("plant_rule_packages") or [])
    if not packages:
        return False
    if row.get("plant_rule_package") not in packages:
        return False

    route_polarity = str(
        route.get("parsed_polarity")
        or route.get("polarity_from_raw")
        or route.get("polarity")
        or ""
    ).upper()
    row_polarity = str(row.get("ion_mode") or row.get("polarity") or "").upper()
    if route_polarity in {"POS", "NEG"} and row_polarity in {"POS", "NEG"} and row_polarity != route_polarity:
        return False

    sample_matrix = str(route.get("sample_matrix") or "")
    parts = split_multi(row.get("plant_part", ""))
    if not parts or sample_matrix in parts:
        return True
    if sample_matrix == "fruit" and parts.intersection({"fruit", "peel", "pulp"}):
        return True
    if sample_matrix == "stem_branch" and parts.intersection({"stem", "branch"}):
        return True
    return "all" in parts


def main() -> None:
    parser = argparse.ArgumentParser(description="Select plant-specific literature targets for an analysis route.")
    parser.add_argument("--route", required=True, help="analysis_route.json from infer_analysis_route.py")
    parser.add_argument(
        "--targets",
        default=str(Path(__file__).resolve().parents[1] / "references" / "plant_literature_targets.csv"),
        help="Plant literature target CSV",
    )
    parser.add_argument("--out", required=True, help="Output CSV with selected targets")
    args = parser.parse_args()

    route = read_json(Path(args.route))
    targets_path = Path(args.targets)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with targets_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    selected = [row for row in rows if row_matches_route(row, route)]
    fieldnames = list(rows[0].keys()) if rows else []
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(selected)

    summary = {
        "route_sample_matrix": route.get("sample_matrix"),
        "plant_rule_packages": route.get("plant_rule_packages"),
        "targets_total": len(rows),
        "targets_selected": len(selected),
        "out": str(out_path),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
