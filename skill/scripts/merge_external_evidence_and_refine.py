from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

from annotation_name_utils import family_key, is_unresolved_family_name, normalize_name


def read_csv(path: str | None) -> list[dict[str, str]]:
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def norm(value: str | None) -> str:
    return " ".join((value or "").strip().lower().split())


def to_float(value: str | None) -> float | None:
    if value in (None, "", "-", "NA", "nan"):
        return None
    try:
        return float(str(value).split()[0])
    except Exception:
        return None


def parse_numbers(text: str | None) -> list[float]:
    out = []
    for token in re.findall(r"\d+(?:\.\d+)?", text or ""):
        try:
            out.append(float(token))
        except ValueError:
            pass
    return out


def ppm(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def normalize_formula(formula: str | None) -> str:
    text = (formula or "").strip()
    text = re.sub(r"^[+-]?\d*", "", text)
    return re.sub(r"[^A-Za-z0-9]", "", text)


def candidate_formula(row: dict[str, str]) -> str:
    for field in (
        "adduct_audit_formula",
        "Formula_used_for_adduct_check",
        "expected_formula",
        "library_formula",
        "candidate_formula",
        "formula",
        "molecularFormula",
    ):
        value = normalize_formula(row.get(field))
        if value:
            return value
    return ""


def first(row: dict[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return ""


def feature_key(row: dict[str, str]) -> str:
    return first(row, "Sample Feature ID", "feature_id", "Feature ID", "peak_id", "Peak")


def candidate_name(row: dict[str, str]) -> str:
    return first(row, "Tentative identification", "annotation", "Candidate / annotation", "name")


def candidate_rt(row: dict[str, str]) -> float | None:
    return to_float(first(row, "RT (min)", "rt_min", "Average Rt(min)", "peakview_rt_min"))


def candidate_mz(row: dict[str, str]) -> float | None:
    return to_float(first(row, "MS (m/z) [M-H]-", "MS (m/z) [M]+", "precursor_mz", "Precursor m/z", "MS actual"))


def fragments(row: dict[str, str]) -> list[float]:
    return parse_numbers(first(row, "MS2 (m/z)", "top_ms2_fragments", "standard_ms2_fragments"))


def has_fragment(row: dict[str, str], target: float, tol: float = 0.05) -> bool:
    return any(abs(value - target) <= tol for value in fragments(row))


def has_neutral_loss(row: dict[str, str], loss: float, aglycone: float, tol: float = 0.08) -> bool:
    mz = candidate_mz(row)
    if mz is None:
        return False
    return abs((mz - aglycone) - loss) <= tol


def refine_name(row: dict[str, str]) -> tuple[str, str]:
    """Refine tentative names conservatively from precursor/fragments/losses.

    This does not assign exact positions unless standards/RT anchors are later merged.
    """
    name = candidate_name(row)
    lower = norm(name)
    mz = candidate_mz(row)
    notes: list[str] = []

    antho = [
        ("cyanidin", 287.055, "Cyanidin"),
        ("pelargonidin", 271.061, "Pelargonidin"),
        ("peonidin", 301.071, "Peonidin"),
        ("delphinidin", 303.050, "Delphinidin"),
        ("petunidin", 317.066, "Petunidin"),
        ("malvidin", 331.082, "Malvidin"),
    ]
    for key, aglycone, label in antho:
        if key in lower or has_fragment(row, aglycone):
            if mz is not None:
                loss = mz - aglycone
                sugar = ""
                if abs(loss - 162.053) <= 0.15:
                    sugar = "hexoside"
                elif abs(loss - 132.042) <= 0.15:
                    sugar = "pentoside/xyloside"
                elif abs(loss - 204.063) <= 0.15:
                    sugar = "acetylhexoside"
                elif abs(loss - 294.095) <= 0.20:
                    sugar = "sambubioside"
                elif abs(loss - 308.111) <= 0.20:
                    sugar = "rutinoside"
                elif abs(loss - 324.106) <= 0.20:
                    sugar = "dihexoside/sophoroside"
                elif abs(loss - 440.153) <= 0.25:
                    sugar = "xylosylrutinoside"
                elif abs(loss - 470.164) <= 0.25:
                    sugar = "glucosylrutinoside"
                if sugar:
                    notes.append(f"anthocyanin aglycone {label} with neutral loss {loss:.3f}; DAD/RT needed for exact glycoside position")
                    return f"{label} {sugar} (position unresolved)", "; ".join(notes)
            return f"{label} anthocyanin derivative", f"aglycone fragment {aglycone:.3f}; DAD/RT needed"

    aglycones = [
        ("quercetin", 301.035, "Quercetin"),
        ("kaempferol", 285.040, "Kaempferol"),
        ("isorhamnetin", 315.051, "Isorhamnetin"),
        ("luteolin", 285.040, "Luteolin/kaempferol isomer"),
        ("taxifolin", 303.050, "Taxifolin"),
    ]
    for key, aglycone, label in aglycones:
        if key in lower or has_fragment(row, aglycone):
            if has_neutral_loss(row, 162.053, aglycone):
                return f"{label} hexoside (position unresolved)", "aglycone + hexose loss; standard/RT anchor needed"
            if has_neutral_loss(row, 146.058, aglycone):
                return f"{label} rhamnoside (position unresolved)", "aglycone + rhamnose loss; standard/RT anchor needed"
            if has_neutral_loss(row, 132.042, aglycone):
                return f"{label} pentoside (position unresolved)", "aglycone + pentose loss; standard/RT anchor needed"
            if has_neutral_loss(row, 176.032, aglycone):
                return f"{label} glucuronide (position unresolved)", "aglycone + glucuronide loss; standard/RT anchor needed"
            if has_neutral_loss(row, 308.111, aglycone):
                return f"{label} rutinoside (position unresolved)", "aglycone + rutinoside loss; standard/RT anchor needed"
            if has_neutral_loss(row, 204.063, aglycone):
                return f"{label} acetylhexoside (position unresolved)", "aglycone + acetylhexose loss; standard/RT anchor needed"
            if has_neutral_loss(row, 248.053, aglycone):
                return f"{label} malonylglucoside (position unresolved)", "aglycone + malonylglucose loss; standard/RT anchor needed"

    return name, ""


def split_reporting_names(original_name: str, refined_name: str, refine_note: str) -> tuple[str, str, str]:
    conservative = refined_name or original_name
    possible_exact = ""
    status = "exact_or_rule_name"
    if refine_note:
        status = "family_or_position_unresolved"
        if original_name and normalize_name(original_name) != normalize_name(conservative):
            possible_exact = original_name
    elif is_unresolved_family_name(original_name):
        status = "family_or_position_unresolved"
    if family_key(original_name) == family_key(conservative) and normalize_name(original_name) != normalize_name(conservative):
        status = "family_or_position_unresolved"
        possible_exact = possible_exact or original_name
    return conservative, possible_exact, status


def index_rows(rows: list[dict[str, str]], keys: list[str]) -> dict[str, dict[str, str]]:
    out = {}
    for row in rows:
        for key in keys:
            value = row.get(key)
            if value:
                out[norm(value)] = row
    return out


def merge_dad(row: dict[str, str], dad_index: dict[str, dict[str, str]]) -> tuple[str, str]:
    key = norm(feature_key(row))
    record = dad_index.get(key) or dad_index.get(norm(candidate_name(row)))
    if not record:
        return "", "not_supplied"
    lmax = first(record, "lambda_max_nm", "lambda max (nm)", "lambda")
    support = first(record, "dad_class_support", "uv_class_support", "support")
    return lmax, support or "review"


def merge_standard(row: dict[str, str], standards: list[dict[str, str]], rt_tol: float, ppm_tol: float, frag_tol: float) -> tuple[str, str]:
    rt = candidate_rt(row)
    mz = candidate_mz(row)
    name = norm(candidate_name(row))
    cand_frags = fragments(row)
    for std in standards:
        std_name = norm(first(std, "compound", "standard_name", "name"))
        if not std_name or (std_name not in name and name not in std_name):
            continue
        std_rt = to_float(first(std, "standard_rt_min", "rt_min"))
        std_mz = to_float(first(std, "standard_precursor_mz", "precursor_mz"))
        if rt is None or mz is None or std_rt is None or std_mz is None:
            continue
        if abs(rt - std_rt) > rt_tol:
            continue
        if abs(ppm(mz, std_mz)) > ppm_tol:
            continue
        std_frags = parse_numbers(first(std, "standard_ms2_fragments", "ms2"))
        shared = sum(1 for frag in std_frags if any(abs(frag - c) <= frag_tol for c in cand_frags))
        if std_frags and shared < max(1, min(3, len(std_frags))):
            continue
        return "confirmed", f"same-method standard match: RT {abs(rt-std_rt):.3f} min, precursor {ppm(mz,std_mz):.2f} ppm, shared fragments {shared}"
    return "", "no_standard_match"


def merge_peakview(row: dict[str, str], peakview_index: dict[str, dict[str, str]]) -> tuple[str, str]:
    record = peakview_index.get(norm(feature_key(row)))
    if not record:
        return "not_reviewed", ""
    bad = []
    if norm(record.get("eic_peak_shape")) == "fail":
        bad.append("bad_peak_shape")
    if norm(record.get("coelution")) == "yes":
        bad.append("coelution")
    if norm(record.get("blank_peak_visible")) == "yes":
        bad.append("blank_signal")
    if norm(record.get("ms1_ms2_aligned")) in {"no", "false", "0"}:
        bad.append("ms1_ms2_not_aligned")
    if norm(record.get("ms2_near_apex")) in {"no", "false", "0"}:
        bad.append("ms2_not_apex")
    if bad:
        return "fail", "; ".join(bad)
    if norm(record.get("eic_peak_shape")) == "pass":
        return "pass", "PeakView EIC/MS1-MS2 review passed"
    return "reviewed", "PeakView reviewed; ambiguous/manual note"


def merge_sirius(row: dict[str, str], sirius_index: dict[str, dict[str, str]]) -> tuple[str, str]:
    record = sirius_index.get(norm(feature_key(row))) or sirius_index.get(norm(candidate_name(row)))
    if not record:
        return "", "not_supplied"
    formula = first(record, "molecularFormula", "formula", "SIRIUS formula", "sirius_formula")
    name = first(record, "name", "structureName", "CSI name")
    clazz = first(record, "class", "CANOPUS class", "npc#class")
    score = first(record, "score", "CSI score", "confidenceScore")
    text = "; ".join(part for part in [formula, name, clazz, f"score={score}" if score else ""] if part)
    expected_formula = candidate_formula(row)
    sirius_formula = normalize_formula(formula)
    if expected_formula and sirius_formula and expected_formula != sirius_formula:
        return "conflict", f"SIRIUS formula {sirius_formula} conflicts with candidate/adduct formula {expected_formula}; {text}"
    return "support", text or "SIRIUS/CANOPUS row present"


def decide_bucket(row: dict[str, str]) -> tuple[str, str]:
    current = first(row, "latest_skill_bucket", "Evidence status")
    standard = row.get("standard_evidence_status", "")
    peakview = row.get("peakview_external_status", "")
    dad = row.get("dad_class_support", "")
    sirius = row.get("sirius_external_status", "")
    lib = to_float(first(row, "Best public library cosine", "library_cosine")) or 0.0
    shared = to_float(first(row, "Best public library shared bins", "library_shared")) or 0.0
    frag_count = to_float(first(row, "fragment_count")) or 0.0

    if standard == "confirmed":
        return "confirmed_level_1", "standard RT + precursor + MS2 match"
    if peakview == "fail":
        if current == "manuscript_main_tentative":
            return "supplementary_high_priority_review", "PeakView failed, demoted"
        return current or "supplementary_high_priority_review", "PeakView failed; keep conservative"
    if sirius == "conflict":
        if current == "manuscript_main_tentative":
            return "supplementary_high_priority_review", "SIRIUS formula conflicts with candidate formula; blocked from main table"
        return current or "supplementary_high_priority_review", "SIRIUS formula conflict; keep for review only"

    support = 0
    support += 1 if peakview == "pass" else 0
    support += 1 if dad and dad not in {"not_supplied", "mismatch"} else 0
    support += 1 if sirius == "support" else 0
    support += 1 if lib >= 0.70 and shared >= 3 else 0
    support += 1 if frag_count >= 2 else 0

    if current == "supplementary_high_priority_review" and support >= 3:
        return "manuscript_main_tentative", f"promoted from high-priority review with {support} independent supports"
    if current:
        return current, f"external support count={support}"
    return "supplementary_high_priority_review" if support >= 2 else "supplementary_low_priority_review", f"external support count={support}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Refine names and merge standards/DAD/PeakView/SIRIUS evidence.")
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--dad-pda")
    parser.add_argument("--standards")
    parser.add_argument("--peakview")
    parser.add_argument("--sirius-summary")
    parser.add_argument("--rt-tol-min", type=float, default=0.10)
    parser.add_argument("--ppm-tol", type=float, default=5.0)
    parser.add_argument("--fragment-tol", type=float, default=0.05)
    args = parser.parse_args()

    rows = read_csv(args.candidates)
    dad_index = index_rows(read_csv(args.dad_pda), ["feature_id", "Feature ID", "Sample Feature ID", "tentative_identification", "compound"])
    standards = read_csv(args.standards)
    peakview_index = index_rows(read_csv(args.peakview), ["feature_id", "Feature ID", "Sample Feature ID"])
    sirius_index = index_rows(read_csv(args.sirius_summary), ["feature_id", "Feature ID", "Sample Feature ID", "name", "structureName"])

    out_rows = []
    for row in rows:
        out = dict(row)
        original_name = candidate_name(out)
        refined, refine_note = refine_name(out)
        out["refined_tentative_identification"] = refined
        out["refinement_note"] = refine_note
        conservative, possible_exact, name_status = split_reporting_names(original_name, refined, refine_note)
        out["conservative_identification"] = conservative
        out["possible_exact_annotation"] = possible_exact
        out["name_resolution_status"] = name_status
        out["normalized_identification"] = normalize_name(conservative)
        out["identification_family_key"] = family_key(conservative)

        lmax, dad_support = merge_dad(out, dad_index)
        out["lambda max (nm)"] = lmax or out.get("lambda max (nm)", out.get("λ max (nm)", ""))
        out["dad_class_support"] = dad_support

        std_status, std_note = merge_standard(out, standards, args.rt_tol_min, args.ppm_tol, args.fragment_tol)
        out["standard_evidence_status"] = std_status or "not_confirmed"
        out["standard_evidence_note"] = std_note

        peakview_status, peakview_note = merge_peakview(out, peakview_index)
        out["peakview_external_status"] = peakview_status
        out["peakview_external_note"] = peakview_note

        sirius_status, sirius_note = merge_sirius(out, sirius_index)
        out["sirius_external_status"] = sirius_status or "not_added"
        out["sirius_external_note"] = sirius_note

        new_bucket, bucket_note = decide_bucket(out)
        out["pre_external_bucket"] = first(row, "latest_skill_bucket", "Evidence status")
        out["latest_skill_bucket"] = new_bucket
        out["external_evidence_gate_note"] = bucket_note
        out_rows.append(out)

    base_fields = list(rows[0].keys()) if rows else []
    extras = [
        "refined_tentative_identification",
        "refinement_note",
        "conservative_identification",
        "possible_exact_annotation",
        "name_resolution_status",
        "normalized_identification",
        "identification_family_key",
        "lambda max (nm)",
        "dad_class_support",
        "standard_evidence_status",
        "standard_evidence_note",
        "peakview_external_status",
        "peakview_external_note",
        "sirius_external_status",
        "sirius_external_note",
        "pre_external_bucket",
        "latest_skill_bucket",
        "external_evidence_gate_note",
    ]
    fieldnames = base_fields + [field for field in extras if field not in base_fields]
    out_path = Path(args.out)
    write_csv(out_path, out_rows, fieldnames)
    summary = {
        "input_rows": len(rows),
        "refined_rows": sum(1 for row in out_rows if row.get("refinement_note")),
        "dad_rows_matched": sum(1 for row in out_rows if row.get("dad_class_support") not in {"", "not_supplied"}),
        "standard_confirmed_rows": sum(1 for row in out_rows if row.get("standard_evidence_status") == "confirmed"),
        "peakview_reviewed_rows": sum(1 for row in out_rows if row.get("peakview_external_status") != "not_reviewed"),
        "sirius_supported_rows": sum(1 for row in out_rows if row.get("sirius_external_status") == "support"),
        "sirius_conflict_rows": sum(1 for row in out_rows if row.get("sirius_external_status") == "conflict"),
    }
    (out_path.with_suffix(".summary.json")).write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
