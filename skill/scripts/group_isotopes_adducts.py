#!/usr/bin/env python
"""Group LC-MS features by isotope, adduct, dimer, and near-duplicate evidence."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

PROTON = 1.007276466812
NA_MINUS_H = 21.981942
K_MINUS_H = 37.955882
NH4_MINUS_H = 17.026549
CL_MINUS_H = 35.976678
FA_MINUS_H = 44.998201
AC_MINUS_H = 59.013851
ISOTOPE_C13 = 1.003355


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if name in row and row[name] not in {"", None}:
            return row[name]
        key = lower.get(name.lower())
        if key and row.get(key):
            return row[key]
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() in {"", "-", "NA", "nan", "None"}:
            return None
        return float(str(value).strip())
    except Exception:
        return None


def ppm_error(observed_delta: float, expected_delta: float, base_mz: float) -> float:
    return (observed_delta - expected_delta) / max(base_mz, 1.0) * 1_000_000.0


def mz_window(mz: float, ppm: float, abs_da: float) -> float:
    return max(abs_da, mz * ppm / 1_000_000.0)


def parse_features(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        mz = to_float(first(row, ["mz", "feature_mz", "precursor_mz", "m/z"]))
        rt = to_float(first(row, ["rt_apex_min", "rt_min", "retention time", "RT (min)", "RT"]))
        height = to_float(first(row, ["height", "area", "max_intensity", "intensity"]))
        if mz is None or rt is None:
            continue
        features.append(
            {
                "idx": idx,
                "feature_id": first(row, ["feature_id", "id", "peak_id"]) or f"F{idx + 1:05d}",
                "mz": mz,
                "rt": rt,
                "height": height or 0.0,
                "adduct": first(row, ["adduct", "ion", "ion_type"]),
                "row": row,
            }
        )
    return sorted(features, key=lambda item: (item["rt"], item["mz"]))


def relation_catalog(polarity: str) -> list[tuple[str, float]]:
    pol = polarity.upper()
    relations = [
        ("M+1 isotope z1", ISOTOPE_C13),
        ("M+2 isotope z1", ISOTOPE_C13 * 2),
        ("near_duplicate_same_mz", 0.0),
    ]
    if pol == "POS":
        relations += [
            ("[M+Na]+ vs [M+H]+", NA_MINUS_H),
            ("[M+K]+ vs [M+H]+", K_MINUS_H),
            ("[M+NH4]+ vs [M+H]+", NH4_MINUS_H),
        ]
    elif pol == "NEG":
        relations += [
            ("[M+Cl]- vs [M-H]-", CL_MINUS_H),
            ("[M+FA-H]- vs [M-H]-", FA_MINUS_H),
            ("[M+CH3COO]- vs [M-H]-", AC_MINUS_H),
        ]
    return relations


def union_find(n: int) -> tuple[list[int], Any, Any]:
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    return parent, find, union


def detect_relations(features: list[dict[str, Any]], polarity: str, ppm: float, abs_da: float, rt_tol: float) -> list[dict[str, Any]]:
    relations: list[dict[str, Any]] = []
    rules = relation_catalog(polarity)
    by_rt = sorted(features, key=lambda item: item["rt"])
    for i, left in enumerate(by_rt):
        for right in by_rt[i + 1 :]:
            rt_delta = abs(float(right["rt"]) - float(left["rt"]))
            if right["rt"] - left["rt"] > rt_tol:
                break
            mz_delta = float(right["mz"]) - float(left["mz"])
            for relation, expected_delta in rules:
                tolerance = mz_window(left["mz"], ppm, abs_da)
                if abs(mz_delta - expected_delta) <= tolerance:
                    relations.append(
                        {
                            "feature_id_a": left["feature_id"],
                            "feature_id_b": right["feature_id"],
                            "mz_a": f"{left['mz']:.6f}",
                            "mz_b": f"{right['mz']:.6f}",
                            "rt_a_min": f"{left['rt']:.5f}",
                            "rt_b_min": f"{right['rt']:.5f}",
                            "rt_delta_min": f"{rt_delta:.5f}",
                            "relation": relation,
                            "expected_delta_da": f"{expected_delta:.6f}",
                            "observed_delta_da": f"{mz_delta:.6f}",
                            "delta_error_ppm_base": f"{ppm_error(mz_delta, expected_delta, left['mz']):.3f}",
                            "height_a": f"{left['height']:.6g}",
                            "height_b": f"{right['height']:.6g}",
                            "height_ratio_b_over_a": f"{(right['height'] / max(left['height'], 1.0)):.6g}",
                            "review_note": "same_feature_group_candidate",
                        }
                    )
    return relations


def annotate_groups(features: list[dict[str, Any]], relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    id_to_index = {feature["feature_id"]: idx for idx, feature in enumerate(features)}
    _, find, union = union_find(len(features))
    for row in relations:
        a = id_to_index.get(row["feature_id_a"])
        b = id_to_index.get(row["feature_id_b"])
        if a is not None and b is not None:
            union(a, b)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for idx, feature in enumerate(features):
        grouped.setdefault(find(idx), []).append(feature)
    group_names = {root: f"G{num:05d}" for num, root in enumerate(sorted(grouped), start=1)}
    feature_relations: dict[str, list[str]] = {feature["feature_id"]: [] for feature in features}
    for row in relations:
        feature_relations[row["feature_id_a"]].append(row["relation"])
        feature_relations[row["feature_id_b"]].append(row["relation"])
    rows: list[dict[str, Any]] = []
    for root, members in grouped.items():
        base = max(members, key=lambda item: item["height"])
        for feature in members:
            rows.append(
                {
                    "feature_group_id": group_names[root],
                    "feature_id": feature["feature_id"],
                    "representative_feature_id": base["feature_id"],
                    "representative_reason": "highest_height_in_group",
                    "mz": f"{feature['mz']:.6f}",
                    "rt_min": f"{feature['rt']:.5f}",
                    "height": f"{feature['height']:.6g}",
                    "adduct": feature.get("adduct", ""),
                    "group_size": len(members),
                    "group_relations": ";".join(sorted(set(feature_relations.get(feature["feature_id"], [])))),
                    "dedup_action": "keep_representative_count_once" if len(members) > 1 else "single_feature",
                }
            )
    return sorted(rows, key=lambda row: (row["feature_group_id"], row["rt_min"], row["mz"]))


def main() -> int:
    parser = argparse.ArgumentParser(description="Group isotope, adduct, dimer, and near-duplicate LC-MS features.")
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--polarity", choices=["POS", "NEG"], required=True)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--abs-da", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.05)
    args = parser.parse_args()

    rows = read_csv(args.features)
    features = parse_features(rows)
    relations = detect_relations(features, args.polarity, args.ppm, args.abs_da, args.rt_tolerance_min)
    group_rows = annotate_groups(features, relations)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "isotope_adduct_relation_audit.csv", relations)
    write_csv(args.out_dir / "isotope_adduct_feature_groups.csv", group_rows)
    summary = {
        "features_input_rows": len(rows),
        "features_with_mz_rt": len(features),
        "relations_detected": len(relations),
        "feature_groups": len({row["feature_group_id"] for row in group_rows}),
        "non_singleton_groups": len({row["feature_group_id"] for row in group_rows if int(row["group_size"]) > 1}),
        "polarity": args.polarity,
        "ppm": args.ppm,
        "abs_da": args.abs_da,
        "rt_tolerance_min": args.rt_tolerance_min,
        "status": "ok",
    }
    (args.out_dir / "isotope_adduct_group_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
