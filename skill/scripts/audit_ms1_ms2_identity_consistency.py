#!/usr/bin/env python
"""Audit whether MS1/adduct evidence and MS2 diagnostic fragments support candidate names."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path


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


def first(row: dict[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return ""


def to_float(value: str | None) -> float | None:
    if value in (None, "", "-", "NA", "nan"):
        return None
    try:
        return float(str(value).split()[0])
    except Exception:
        return None


def norm(text: str | None) -> str:
    return " ".join((text or "").lower().replace("_", " ").split())


def parse_fragments(text: str | None) -> list[float]:
    vals: list[float] = []
    for token in re.split(r"[;\s,/]+", text or ""):
        if ":" in token:
            token = token.split(":", 1)[0]
        value = to_float(token)
        if value is not None:
            vals.append(value)
    return vals


def find_hits(fragments: list[float], targets: list[float], tol: float) -> list[str]:
    hits = []
    for target in targets:
        for frag in fragments:
            if abs(frag - target) <= tol:
                hits.append(f"{target:.4f}->{frag:.4f}")
                break
    return hits


def index_rows(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {}
    for row in rows:
        for key in ("feature_id", "Feature ID", "peak_id", "Peak"):
            value = row.get(key)
            if value:
                out[value] = row
    return out


def candidate_name(row: dict[str, str]) -> str:
    return first(
        row,
        "Conservative_identification",
        "conservative_identification",
        "Tentative identification",
        "best_library_compound",
        "library_compound",
        "annotation",
    )


def feature_id(row: dict[str, str]) -> str:
    return first(row, "feature_id", "Feature ID", "peak_id", "Peak")


def precursor_mz(row: dict[str, str], feature: dict[str, str]) -> float | None:
    return to_float(first(row, "Observed_precursor_mz", "precursor_mz", "feature_mz", "Observed precursor m/z")) or to_float(
        feature.get("precursor_mz")
    )


def expected_fragments(name: str, formula: str, polarity: str, precursor: float | None) -> tuple[list[float], list[str]]:
    text = norm(name)
    formula = formula.strip()
    pol = polarity.upper()
    targets: list[float] = []
    notes: list[str] = []

    anthocyanins = [
        ("cyanidin", {"C21H21O11", "C26H29O15", "C27H31O16", "C27H31O15", "C30H29O13", "C32H39O19", "C33H41O20", "C20H19O10", "C23H23O12"}, 287.055, "cyanidin aglycone"),
        ("pelargonidin", {"C21H21O10", "C26H29O14", "C27H31O14", "C33H41O19"}, 271.061, "pelargonidin aglycone"),
        ("peonidin", {"C22H23O11", "C28H33O15", "C28H33O16"}, 301.071, "peonidin aglycone"),
        ("delphinidin", {"C21H21O12", "C27H31O16"}, 303.050, "delphinidin aglycone"),
        ("petunidin", {"C22H23O12"}, 317.066, "petunidin aglycone"),
        ("malvidin", {"C23H25O12"}, 331.082, "malvidin aglycone"),
    ]
    for key, formulas, aglycone, note in anthocyanins:
        if key in text or formula in formulas:
            targets.append(aglycone)
            notes.append(note)

    if "quercetin" in text or formula in {"C21H20O12", "C27H30O16"}:
        targets.append(303.050 if pol == "POS" else 301.035)
        notes.append("quercetin aglycone")
    if "isorhamnetin" in text or formula in {"C22H22O12", "C28H32O16"}:
        targets.append(317.066 if pol == "POS" else 315.051)
        notes.append("isorhamnetin aglycone")
    if "kaempferol" in text or formula == "C21H20O11":
        targets.append(287.055 if pol == "POS" else 285.040)
        notes.append("kaempferol aglycone")
    if "methoxy quercetin" in text or "methoxy-quercetin" in text or formula == "C22H22O11":
        targets.append(317.066 if pol == "POS" else 315.051)
        notes.append("methoxy-quercetin/isorhamnetin-like aglycone")
    if "rutin" in text or "rutinoside" in text or formula in {"C27H30O16", "C28H32O16"}:
        notes.append("rutinoside/disaccharide neutral loss expected")
        if precursor is not None:
            loss_target = precursor - (303.050 if ("quercetin" in text or formula == "C27H30O16") and pol == "POS" else 317.066)
            if abs(loss_target - 308.111) <= 0.5:
                notes.append("precursor-to-aglycone loss near 308")
    return targets, notes


def name_formula_conflict(name: str, formula: str) -> str:
    text = norm(name)
    if "hexoside" in text and formula in {"C27H30O16", "C28H32O16"}:
        return "name_says_hexoside_but_formula_is_disaccharide_or_rutinoside"
    if ("rutin" in text or "rutinoside" in text) and formula in {"C21H20O12", "C22H22O12"}:
        return "name_says_rutinoside_but_formula_is_hexoside"
    return ""


def audit_row(
    row: dict[str, str],
    feature: dict[str, str],
    adduct: dict[str, str],
    fragment_tol: float,
) -> dict[str, str]:
    out = dict(row)
    fid = feature_id(row)
    name = candidate_name(row)
    formula = first(adduct, "Formula_used_for_adduct_check", "adduct_audit_formula", "formula", "sirius_formula")
    polarity = first(adduct, "True_raw_polarity_from_mzML", "adduct_audit_polarity", "polarity")
    precursor = precursor_mz(row, feature)
    fragments = parse_fragments(first(feature, "top_ms2_fragments", "MS2 (m/z)", "Top_MS2_mz"))
    expected, expected_notes = expected_fragments(name, formula, polarity, precursor)
    hits = find_hits(fragments, expected, fragment_tol)
    adduct_gate = first(adduct, "Adduct_gate", "adduct_gate")
    name_conflict = name_formula_conflict(name, formula)

    problems: list[str] = []
    supports: list[str] = []
    if adduct_gate and adduct_gate not in {"pass_main_precursor_adduct", "review_precursor_adduct_borderline"}:
        problems.append(f"adduct_gate={adduct_gate}")
    elif adduct_gate:
        supports.append(f"adduct_gate={adduct_gate}")

    if expected:
        if hits:
            supports.append("diagnostic_aglycone_hits=" + "; ".join(hits))
        else:
            problems.append("missing_expected_aglycone_fragment")
    else:
        problems.append("no_class_specific_ms2_rule_available")

    if name_conflict:
        problems.append(name_conflict)

    if not fragments:
        problems.append("no_ms2_fragments_available")

    if any(p.startswith("adduct_gate=conflict") for p in problems) or "missing_expected_aglycone_fragment" in problems:
        if hits and not any(p.startswith("adduct_gate=conflict") for p in problems):
            status = "review_ms1_ms2_partial"
        else:
            status = "ms1_ms2_conflict_demote"
    elif name_conflict:
        status = "review_name_formula_level_conflict"
    elif hits and adduct_gate == "pass_main_precursor_adduct":
        status = "ms1_ms2_consistent"
    else:
        status = "review_insufficient_rule_or_borderline"

    out.update(
        {
            "identity_audit_feature_id": fid,
            "identity_audit_name": name,
            "identity_audit_formula": formula,
            "identity_audit_polarity": polarity,
            "identity_audit_precursor_mz": f"{precursor:.6f}" if precursor is not None else "",
            "expected_diagnostic_fragments": "; ".join(f"{x:.4f}" for x in expected),
            "expected_diagnostic_basis": "; ".join(expected_notes),
            "observed_diagnostic_hits": "; ".join(hits),
            "identity_consistency_status": status,
            "identity_supports": "; ".join(supports),
            "identity_problems": "; ".join(problems),
        }
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit MS1/MS2 identity consistency for LC-MS/MS candidate rows.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--adduct-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--fragment-tol", type=float, default=0.08)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    features = index_rows(read_csv(args.features))
    adducts = index_rows(read_csv(args.adduct_audit))
    rows = [
        audit_row(row, features.get(feature_id(row), {}), adducts.get(feature_id(row), {}), args.fragment_tol)
        for row in candidates
    ]

    base_fields = list(candidates[0].keys()) if candidates else []
    extras = [
        "identity_audit_feature_id",
        "identity_audit_name",
        "identity_audit_formula",
        "identity_audit_polarity",
        "identity_audit_precursor_mz",
        "expected_diagnostic_fragments",
        "expected_diagnostic_basis",
        "observed_diagnostic_hits",
        "identity_consistency_status",
        "identity_supports",
        "identity_problems",
    ]
    fields = base_fields + [field for field in extras if field not in base_fields]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "ms1_ms2_identity_consistency_audit.csv", rows, fields)
    summary = {
        "rows": len(rows),
        "identity_consistency_counts": dict(Counter(row.get("identity_consistency_status", "") for row in rows)),
    }
    (args.out_dir / "ms1_ms2_identity_consistency_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
