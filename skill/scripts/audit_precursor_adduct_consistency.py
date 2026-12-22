#!/usr/bin/env python
"""Audit precursor m/z, adduct, and polarity consistency for LC-MS/MS candidates."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

PROTON = 1.007276466621
ELECTRON = 0.000548579909
NA = 22.9897692820
K = 38.9637064864
CL = 34.968852682
FA = 46.005479303

ELEMENT_MASS = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "P": 30.97376199842,
    "S": 31.9720711744,
}

KNOWN_FORMULAS = {
    "cyanidin-3-glucoside": "C21H21O11",
    "cyanidin 3 glucoside": "C21H21O11",
    "cyanidin glucoside": "C21H21O11",
    "cyanidin-3-sambubioside": "C26H29O15",
    "cyanidin sambubioside": "C26H29O15",
    "cyanidin-3-sophoroside": "C27H31O16",
    "cyanidin sophoroside": "C27H31O16",
    "cyanidin dihexoside": "C27H31O16",
    "cyanidin-3-rutinoside": "C27H31O15",
    "cyanidin rutinoside": "C27H31O15",
    "cyanidin coumaroylhexoside": "C30H29O13",
    "cyanidin-3-xylosylrutinoside": "C32H39O19",
    "cyanidin xylosylrutinoside": "C32H39O19",
    "cyanidin-3-glucosylrutinoside": "C33H41O20",
    "cyanidin glucosylrutinoside": "C33H41O20",
    "cyanidin-3-xyloside": "C20H19O10",
    "cyanidin xyloside": "C20H19O10",
    "cyanidin pentoside": "C20H19O10",
    "cyanidin-3-acetylhexoside": "C23H23O12",
    "cyanidin acetylhexoside": "C23H23O12",
    "delphinidin-3-glucoside": "C21H21O12",
    "delphinidin glucoside": "C21H21O12",
    "delphinidin-3-rutinoside": "C27H31O16",
    "delphinidin rutinoside": "C27H31O16",
    "petunidin-3-glucoside": "C22H23O12",
    "petunidin glucoside": "C22H23O12",
    "malvidin-3-glucoside": "C23H25O12",
    "malvidin glucoside": "C23H25O12",
    "peonidin-3-glucoside": "C22H23O11",
    "peonidin glucoside": "C22H23O11",
    "peonidin-3-rutinoside": "C28H33O15",
    "peonidin rutinoside": "C28H33O15",
    "peonidin-3,5-diglucoside": "C28H33O16",
    "peonidin diglucoside": "C28H33O16",
    "pelargonidin-3-glucoside": "C21H21O10",
    "pelargonidin glucoside": "C21H21O10",
    "pelargonidin-3-sambubioside": "C26H29O14",
    "pelargonidin sambubioside": "C26H29O14",
    "pelargonidin-3-rutinoside": "C27H31O14",
    "pelargonidin rutinoside": "C27H31O14",
    "pelargonidin-3-glucosylrutinoside": "C33H41O19",
    "pelargonidin glucosylrutinoside": "C33H41O19",
    "rutin": "C27H30O16",
    "quercetin rutinoside": "C27H30O16",
    "quercetin-3-o-rutinoside": "C27H30O16",
    "quercetin 3-o-rutinoside": "C27H30O16",
    "quercetin": "C15H10O7",
    "kaempferol": "C15H10O6",
    "isorhamnetin": "C16H12O7",
    "isorhamnetin hexoside": "C22H22O12",
    "isorhamnetin glucoside": "C22H22O12",
    "isorhamnetin-3-o-glucoside": "C22H22O12",
    "isorhamnetin 3 o glucoside": "C22H22O12",
    "isorhamnetin rutinoside": "C28H32O16",
    "isorhamnetin-3-o-rutinoside": "C28H32O16",
    "isorhamnetin-3-o-galactoside-6-rhamnoside": "C28H32O16",
    "isorhamnetin 3 o galactoside 6 rhamnoside": "C28H32O16",
    "isorhamnetin galactoside rhamnoside": "C28H32O16",
    "narcissin": "C28H32O16",
    "hyperoside": "C21H20O12",
    "quercetin hexoside": "C21H20O12",
    "quercetin glucoside": "C21H20O12",
    "quercetin-4-o-glucoside": "C21H20O12",
    "quercetin 4 o glucoside": "C21H20O12",
    "quercetin-3-o-glucopyranoside": "C21H20O12",
    "quercetin 3 o glucopyranoside": "C21H20O12",
    "quercetin galactoside": "C21H20O12",
    "quercetin-3-o-beta-glucopyranosyl-7-o-alpha-rhamnopyranoside": "C27H30O16",
    "quercetin 3 o beta glucopyranosyl 7 o alpha rhamnopyranoside": "C27H30O16",
    "quercetin-3-glucoside-7-rhamnoside": "C27H30O16",
    "quer-3-glc-7-rha": "C27H30O16",
    "methoxy-quercetin deoxyhexoside": "C22H22O11",
    "methoxy-quercetin-o-deoxyhexoside": "C22H22O11",
    "methoxy quercetin o deoxyhexoside": "C22H22O11",
    "methylquercetin deoxyhexoside": "C22H22O11",
    "kaempferol hexoside": "C21H20O11",
    "kaempferol glucoside": "C21H20O11",
    "chlorogenic acid": "C16H18O9",
    "caffeoylquinic acid": "C16H18O9",
    "caffeic acid": "C9H8O4",
    "ferulic acid": "C10H10O4",
}


def read_csv(path: Path) -> list[dict[str, str]]:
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


def searchable_name(text: str | None) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", norm(text)).strip() + " "


def normalize_formula(formula: str) -> str:
    formula = formula.strip()
    formula = re.sub(r"^[+-]?\d*", "", formula)
    formula = re.sub(r"[^A-Za-z0-9]", "", formula)
    return formula


def parse_formula(formula: str) -> dict[str, int] | None:
    formula = normalize_formula(formula)
    if not formula:
        return None
    counts: dict[str, int] = {}
    pos = 0
    for match in re.finditer(r"([A-Z][a-z]?)(\d*)", formula):
        if match.start() != pos:
            return None
        element, count_text = match.groups()
        if element not in ELEMENT_MASS:
            return None
        counts[element] = counts.get(element, 0) + int(count_text or "1")
        pos = match.end()
    if pos != len(formula):
        return None
    return counts


def neutral_mass(formula: str) -> float | None:
    counts = parse_formula(formula)
    if not counts:
        return None
    return sum(ELEMENT_MASS[element] * count for element, count in counts.items())


def ppm(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def candidate_name(row: dict[str, str]) -> str:
    return first(
        row,
        "conservative_identification",
        "Tentative identification",
        "best_library_compound",
        "library_compound",
        "annotation",
        "Candidate / annotation",
        "name",
    )


def formula_from_known_name(text: str) -> str:
    searchable = searchable_name(text)
    for key, formula in sorted(KNOWN_FORMULAS.items(), key=lambda item: len(item[0]), reverse=True):
        key_search = searchable_name(key).strip()
        if f" {key_search} " in searchable:
            return formula
    return ""


def candidate_formula(row: dict[str, str]) -> str:
    for field in ("best_library_compound", "library_compound", "library_raw_name"):
        formula = formula_from_known_name(row.get(field, ""))
        if formula:
            return formula
    conservative_formula = formula_from_known_name(candidate_name(row))
    if conservative_formula:
        return conservative_formula
    for field in (
        "expected_formula",
        "library_formula",
        "formula",
        "molecularFormula",
        "candidate_formula",
        "sirius_formula",
        "SIRIUS formula",
    ):
        value = normalize_formula(row.get(field, ""))
        if value:
            return value
    return ""


def is_broad_candidate_name(text: str) -> bool:
    t = norm(text)
    return any(word in t for word in ("isomer", "isomeric", "related candidate", "derivative", "glycoside"))


def candidate_mz(row: dict[str, str]) -> float | None:
    return to_float(
        first(
            row,
            "precursor_mz",
            "feature_mz",
            "Observed precursor m/z",
            "MS (m/z) [M-H]-",
            "MS (m/z) [M]+",
            "Precursor m/z",
            "MS actual",
        )
    )


def feature_id(row: dict[str, str]) -> str:
    return first(row, "feature_id", "Feature ID", "Sample Feature ID", "peak_id", "Peak")


def infer_polarity(row: dict[str, str], default: str) -> str:
    if default.upper() in {"NEG", "POS"}:
        return default.upper()
    text = " ".join(
        [
            default,
            row.get("polarity", ""),
            row.get("source_file", ""),
            row.get("sample_group", ""),
            row.get("filename", ""),
        ]
    ).lower()
    if "neg" in text or "[m-h]-" in text:
        return "NEG"
    if "pos" in text or "[m+h]+" in text:
        return "POS"
    return default.upper()


def adducts_for_mass(mass: float) -> dict[str, tuple[str, float]]:
    return {
        "[M-H]-": ("NEG", mass - PROTON),
        "[M+Cl]-": ("NEG", mass + CL),
        "[M+FA-H]-": ("NEG", mass + FA - PROTON),
        "[M]+": ("POS", mass - ELECTRON),
        "[M+H]+": ("POS", mass + PROTON),
        "[M+Na]+": ("POS", mass + NA),
        "[M+K]+": ("POS", mass + K),
    }


def audit_row(row: dict[str, str], default_polarity: str, main_ppm: float, review_ppm: float) -> dict[str, str]:
    out = dict(row)
    mz = candidate_mz(row)
    formula = candidate_formula(row)
    name = candidate_name(row)
    pol = infer_polarity(row, default_polarity)
    out["adduct_audit_formula"] = formula
    out["adduct_audit_polarity"] = pol

    mass = neutral_mass(formula)
    if mz is None or mass is None:
        out["adduct_gate"] = "not_checked_missing_mz_or_formula"
        out["adduct_gate_note"] = "No usable precursor m/z or formula; do not promote from library name alone."
        return out

    broad_name = is_broad_candidate_name(name)
    has_specific_library_formula = any(
        formula_from_known_name(row.get(field, ""))
        for field in ("best_library_compound", "library_compound", "library_raw_name")
    )

    candidates = []
    for adduct, (adduct_pol, theoretical) in adducts_for_mass(mass).items():
        err = ppm(mz, theoretical)
        candidates.append((abs(err), err, adduct, adduct_pol, theoretical))
    candidates.sort(key=lambda item: item[0])

    best_abs, best_err, best_adduct, best_pol, best_theoretical = candidates[0]
    same_polarity = [item for item in candidates if item[3] == pol]
    same_best = same_polarity[0] if same_polarity else None

    out["best_adduct_any_polarity"] = best_adduct
    out["best_adduct_any_theoretical_mz"] = f"{best_theoretical:.6f}"
    out["best_adduct_any_ppm"] = f"{best_err:.2f}"
    out["best_adduct_same_polarity"] = same_best[2] if same_best else ""
    out["best_adduct_same_polarity_theoretical_mz"] = f"{same_best[4]:.6f}" if same_best else ""
    out["best_adduct_same_polarity_ppm"] = f"{same_best[1]:.2f}" if same_best else ""

    if same_best and same_best[0] <= main_ppm:
        out["adduct_gate"] = "pass_main_precursor_adduct"
        out["adduct_gate_note"] = f"{same_best[2]} matches {pol} within {same_best[1]:.2f} ppm."
    elif same_best and same_best[0] <= review_ppm:
        out["adduct_gate"] = "review_precursor_adduct_borderline"
        out["adduct_gate_note"] = f"{same_best[2]} matches {pol} only borderline at {same_best[1]:.2f} ppm."
    elif best_abs <= review_ppm and best_pol != pol:
        out["adduct_gate"] = "conflict_opposite_polarity_adduct"
        out["adduct_gate_note"] = (
            f"Observed m/z fits {best_adduct} in {best_pol} at {best_err:.2f} ppm, "
            f"but the dataset/candidate polarity is {pol}; do not promote."
        )
    elif broad_name and not has_specific_library_formula:
        out["adduct_gate"] = "review_formula_name_unresolved"
        out["adduct_gate_note"] = (
            "Candidate name is broad/unresolved and the checked formula may not be exact; "
            "keep in review unless formula/adduct is resolved from SIRIUS/PubChem/standard evidence."
        )
    else:
        out["adduct_gate"] = "conflict_no_plausible_adduct"
        out["adduct_gate_note"] = (
            f"No allowed {pol} adduct matches within {review_ppm:g} ppm; "
            f"closest is {best_adduct} at {best_err:.2f} ppm."
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit candidate precursor m/z against formula-derived adducts and polarity.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--polarity", choices=["NEG", "POS", ""], default="")
    parser.add_argument("--main-ppm", type=float, default=5.0)
    parser.add_argument("--review-ppm", type=float, default=10.0)
    args = parser.parse_args()

    rows = read_csv(args.candidates)
    out_rows = [audit_row(row, args.polarity, args.main_ppm, args.review_ppm) for row in rows]
    fields = list(rows[0].keys()) if rows else []
    extras = [
        "adduct_audit_formula",
        "adduct_audit_polarity",
        "best_adduct_any_polarity",
        "best_adduct_any_theoretical_mz",
        "best_adduct_any_ppm",
        "best_adduct_same_polarity",
        "best_adduct_same_polarity_theoretical_mz",
        "best_adduct_same_polarity_ppm",
        "adduct_gate",
        "adduct_gate_note",
    ]
    write_csv(args.out, out_rows, fields + [field for field in extras if field not in fields])

    summary = {
        "rows": len(out_rows),
        "adduct_gate_counts": dict(Counter(row.get("adduct_gate", "") for row in out_rows)),
        "polarity": args.polarity or "inferred_from_rows",
        "main_ppm": args.main_ppm,
        "review_ppm": args.review_ppm,
    }
    args.out.with_suffix(".summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
