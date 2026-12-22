#!/usr/bin/env python3
"""Normalize SIRIUS 6 summaries into current-feature evidence rows."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Iterable


FORMULA_FILE = "formula_identifications.csv"
STRUCTURE_FILE = "structure_identifications.csv"
CANOPUS_FILES = ("canopus_formula_summary.csv", "canopus_structure_summary.csv")

OUTPUT_FIELDS = [
    "feature_id",
    "sirius_evidence_status",
    "sirius_evidence_scope",
    "sirius_mapping_feature_id",
    "sirius_formula",
    "sirius_formula_rank",
    "sirius_adduct",
    "sirius_formula_score",
    "sirius_zodiac_score",
    "sirius_explained_intensity",
    "sirius_mass_error_ppm",
    "sirius_structure",
    "sirius_structure_rank",
    "sirius_structure_score",
    "sirius_confidence_exact",
    "sirius_confidence_approximate",
    "sirius_inchikey",
    "sirius_smiles",
    "sirius_pubchem_ids",
    "sirius_canopus_pathway",
    "sirius_canopus_pathway_probability",
    "sirius_canopus_superclass",
    "sirius_canopus_superclass_probability",
    "sirius_canopus_class",
    "sirius_canopus_class_probability",
    "sirius_classyfire_superclass",
    "sirius_classyfire_class",
    "sirius_classyfire_subclass",
    "feature_precursor_mz",
    "sirius_ion_mass",
    "sirius_feature_mz_error_ppm",
    "feature_rt_min",
    "sirius_rt_min",
    "sirius_feature_rt_error_min",
    "sirius_formula_source",
    "sirius_structure_source",
    "sirius_canopus_source",
    "sirius_conflicts",
    "sirius_identity_limitation",
]


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: Iterable[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = name if name in row else lower.get(name.lower())
        if key is not None and str(row.get(key, "")).strip():
            return str(row[key]).strip()
    return ""


def as_float(value: str) -> float | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def rank_value(row: dict[str, str], names: Iterable[str]) -> tuple[float, float]:
    rank = as_float(first(row, names))
    score = as_float(first(row, ["ConfidenceScoreExact", "SiriusScoreNormalized", "CSI:FingerIDScore", "SiriusScore"]))
    return (rank if rank is not None else math.inf, -(score if score is not None else -math.inf))


def mapping_id(row: dict[str, str]) -> str:
    return first(row, ["mappingFeatureId", "feature_id", "Feature ID"])


def index_best(rows: list[dict[str, str]], rank_names: Iterable[str]) -> dict[str, dict[str, str]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        feature_id = mapping_id(row)
        if feature_id:
            grouped.setdefault(feature_id, []).append(row)
    return {feature_id: min(items, key=lambda row: rank_value(row, rank_names)) for feature_id, items in grouped.items()}


def locate(summary_dir: Path, filename: str) -> Path | None:
    direct = summary_dir / filename
    if direct.is_file():
        return direct
    hits = sorted(path for path in summary_dir.rglob(filename) if path.is_file())
    return hits[0] if hits else None


def feature_index(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = first(row, ["feature_id", "Feature ID", "peak_id", "id"])
        if feature_id and feature_id not in out:
            out[feature_id] = row
    return out


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def evidence_scope(structure: dict[str, str], canopus: dict[str, str]) -> str:
    layers = ["formula"]
    if canopus:
        layers.append("class")
    if structure:
        layers.append("structure")
    return "+".join(layers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feature-table", required=True, type=Path)
    parser.add_argument("--summary-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--abs-da", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    args = parser.parse_args()

    formula_path = locate(args.summary_dir, FORMULA_FILE)
    structure_path = locate(args.summary_dir, STRUCTURE_FILE)
    canopus_paths = [path for filename in CANOPUS_FILES if (path := locate(args.summary_dir, filename))]
    formula_rows = read_csv(formula_path)
    structure_rows = read_csv(structure_path)
    canopus_rows: list[dict[str, str]] = []
    for path in canopus_paths:
        for row in read_csv(path):
            row = dict(row)
            row["_source_file"] = str(path)
            canopus_rows.append(row)

    features = feature_index(read_csv(args.feature_table))
    formulas = index_best(formula_rows, ["formulaRank"])
    structures = index_best(structure_rows, ["structurePerIdRank", "formulaRank"])
    canopus = index_best(canopus_rows, ["formulaRank"])
    accepted: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []

    for mapped_id, formula in formulas.items():
        feature = features.get(mapped_id)
        reasons: list[str] = []
        feature_mz = as_float(first(feature or {}, ["precursor_mz", "mz", "feature_mz", "m/z"]))
        feature_rt = as_float(first(feature or {}, ["rt_min", "rt_apex_min", "feature_rt_apex_min", "feature_rt"]))
        sirius_mz = as_float(first(formula, ["ionMass"]))
        sirius_rt = as_float(first(formula, ["retentionTimeInMinutes"]))
        mz_error_ppm: float | None = None
        rt_error: float | None = None

        if feature is None:
            reasons.append("mappingFeatureId_not_in_current_feature_table")
        if feature_mz is None or sirius_mz is None:
            reasons.append("feature_or_sirius_mz_missing")
        else:
            mz_error_da = abs(sirius_mz - feature_mz)
            mz_error_ppm = mz_error_da / feature_mz * 1e6 if feature_mz else math.inf
            if mz_error_da > max(args.abs_da, abs(feature_mz) * args.ppm * 1e-6):
                reasons.append("current_feature_mz_mismatch")
        if feature_rt is None or sirius_rt is None:
            reasons.append("feature_or_sirius_rt_missing")
        else:
            rt_error = abs(sirius_rt - feature_rt)
            if rt_error > args.rt_tolerance_min:
                reasons.append("current_feature_rt_mismatch")

        if reasons:
            rejected.append(
                {
                    "mappingFeatureId": mapped_id,
                    "molecularFormula": first(formula, ["molecularFormula"]),
                    "feature_precursor_mz": "" if feature_mz is None else f"{feature_mz:.8f}",
                    "sirius_ion_mass": "" if sirius_mz is None else f"{sirius_mz:.8f}",
                    "feature_rt_min": "" if feature_rt is None else f"{feature_rt:.6f}",
                    "sirius_rt_min": "" if sirius_rt is None else f"{sirius_rt:.6f}",
                    "rejection_reasons": ";".join(reasons),
                }
            )
            continue

        structure = structures.get(mapped_id, {})
        class_row = canopus.get(mapped_id, {})
        conflicts: list[str] = []
        formula_name = first(formula, ["molecularFormula"])
        structure_formula = first(structure, ["molecularFormula"])
        canopus_formula = first(class_row, ["molecularFormula"])
        if structure_formula and formula_name and structure_formula != formula_name:
            conflicts.append("top_structure_formula_differs_from_top_formula")
        if canopus_formula and formula_name and canopus_formula != formula_name:
            conflicts.append("canopus_formula_differs_from_top_formula")

        accepted.append(
            {
                "feature_id": mapped_id,
                "sirius_evidence_status": "strict_current_feature_match",
                "sirius_evidence_scope": evidence_scope(structure, class_row),
                "sirius_mapping_feature_id": mapped_id,
                "sirius_formula": formula_name,
                "sirius_formula_rank": first(formula, ["formulaRank"]),
                "sirius_adduct": first(formula, ["adduct"]),
                "sirius_formula_score": first(formula, ["SiriusScoreNormalized", "SiriusScore"]),
                "sirius_zodiac_score": first(formula, ["ZodiacScore"]),
                "sirius_explained_intensity": first(formula, ["explainedIntensity"]),
                "sirius_mass_error_ppm": first(formula, ["massErrorPrecursor(ppm)"]),
                "sirius_structure": first(structure, ["name"]),
                "sirius_structure_rank": first(structure, ["structurePerIdRank"]),
                "sirius_structure_score": first(structure, ["CSI:FingerIDScore"]),
                "sirius_confidence_exact": first(structure, ["ConfidenceScoreExact"]),
                "sirius_confidence_approximate": first(structure, ["ConfidenceScoreApproximate"]),
                "sirius_inchikey": first(structure, ["InChIkey2D"]),
                "sirius_smiles": first(structure, ["smiles"]),
                "sirius_pubchem_ids": first(structure, ["pubchemids"]),
                "sirius_canopus_pathway": first(class_row, ["NPC#pathway"]),
                "sirius_canopus_pathway_probability": first(class_row, ["NPC#pathway Probability"]),
                "sirius_canopus_superclass": first(class_row, ["NPC#superclass"]),
                "sirius_canopus_superclass_probability": first(class_row, ["NPC#superclass Probability"]),
                "sirius_canopus_class": first(class_row, ["NPC#class"]),
                "sirius_canopus_class_probability": first(class_row, ["NPC#class Probability"]),
                "sirius_classyfire_superclass": first(class_row, ["ClassyFire#superclass"]),
                "sirius_classyfire_class": first(class_row, ["ClassyFire#class"]),
                "sirius_classyfire_subclass": first(class_row, ["ClassyFire#subclass"]),
                "feature_precursor_mz": f"{feature_mz:.8f}",
                "sirius_ion_mass": f"{sirius_mz:.8f}",
                "sirius_feature_mz_error_ppm": f"{mz_error_ppm:.4f}",
                "feature_rt_min": f"{feature_rt:.6f}",
                "sirius_rt_min": f"{sirius_rt:.6f}",
                "sirius_feature_rt_error_min": f"{rt_error:.6f}",
                "sirius_formula_source": str(formula_path or ""),
                "sirius_structure_source": str(structure_path or "") if structure else "",
                "sirius_canopus_source": first(class_row, ["_source_file"]),
                "sirius_conflicts": ";".join(conflicts) if conflicts else "none",
                "sirius_identity_limitation": "in_silico_candidate_not_confirmed_without_authentic_standard",
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    evidence_csv = args.out_dir / "sirius_feature_evidence.csv"
    rejected_csv = args.out_dir / "sirius_feature_mapping_rejected.csv"
    write_csv(evidence_csv, accepted, OUTPUT_FIELDS)
    write_csv(
        rejected_csv,
        rejected,
        [
            "mappingFeatureId",
            "molecularFormula",
            "feature_precursor_mz",
            "sirius_ion_mass",
            "feature_rt_min",
            "sirius_rt_min",
            "rejection_reasons",
        ],
    )
    summary = {
        "status": "complete_current_feature_evidence" if accepted else "blocked_missing_current_feature_match",
        "feature_table": str(args.feature_table),
        "summary_dir": str(args.summary_dir),
        "formula_summary": str(formula_path or ""),
        "structure_summary": str(structure_path or ""),
        "canopus_summaries": [str(path) for path in canopus_paths],
        "formula_rows": len(formula_rows),
        "structure_rows": len(structure_rows),
        "canopus_rows": len(canopus_rows),
        "strict_current_feature_rows": len(accepted),
        "rejected_mapping_rows": len(rejected),
        "formula_only_rows": sum(row["sirius_evidence_scope"] == "formula" for row in accepted),
        "rows_with_canopus": sum("class" in row["sirius_evidence_scope"] for row in accepted),
        "rows_with_structure": sum("structure" in row["sirius_evidence_scope"] for row in accepted),
        "confirmed_level1_rows": 0,
        "tolerances": {"ppm": args.ppm, "abs_da": args.abs_da, "rt_tolerance_min": args.rt_tolerance_min},
    }
    (args.out_dir / "sirius_feature_evidence_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0 if accepted else 2


if __name__ == "__main__":
    raise SystemExit(main())
