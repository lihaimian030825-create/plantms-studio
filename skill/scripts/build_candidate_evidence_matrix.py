#!/usr/bin/env python
"""Build Step 6 evidence matrix from the Step 5 candidate universe."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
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
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def norm(value: str | None) -> str:
    return " ".join((value or "").strip().lower().split())


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        key = lower.get(name.lower())
        if key:
            return row.get(key, "")
    return ""


def to_float(value: str | None) -> float | None:
    try:
        if value is None or str(value).strip() in {"", "-", "NA", "nan", "None"}:
            return None
        return float(str(value).strip().split()[0])
    except Exception:
        return None


def feature_id(row: dict[str, str], index: int = 0) -> str:
    return first(row, ["feature_id", "Feature ID", "Sample Feature ID", "peak_id", "Peak", "id"]) or f"F{index + 1:05d}"


def candidate_name(row: dict[str, str]) -> str:
    return first(
        row,
        [
            "conservative_identification",
            "Tentative identification",
            "tentative_identification",
            "annotation",
            "candidate_annotations",
            "candidate_name",
            "name",
            "library_compound",
        ],
    )


def candidate_family(row: dict[str, str]) -> str:
    text = norm(candidate_name(row))
    replacements = [
        (r"\b\d[- ]", ""),
        (r"\b[345][-,]?[o]?-", ""),
        (r"\bhexoside\b", "glycoside"),
        (r"\brutinoside\b", "glycoside"),
        (r"\bglucoside\b", "glycoside"),
        (r"\bpentoside\b", "glycoside"),
        (r"\bisomer\b", ""),
        (r"\bposition unresolved\b", ""),
    ]
    for pattern, repl in replacements:
        text = re.sub(pattern, repl, text)
    return " ".join(text.split())


def index_by_feature(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for idx, row in enumerate(rows):
        key = norm(feature_id(row, idx))
        if key:
            out.setdefault(key, []).append(row)
    return out


def index_by_name(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        for key in {norm(candidate_name(row)), candidate_family(row)}:
            if key:
                out.setdefault(key, []).append(row)
    return out


def best_library(rows: list[dict[str, str]]) -> tuple[str, float, int, str]:
    best_name = ""
    best_score = 0.0
    best_shared = 0
    best_source = ""
    for row in rows:
        score = to_float(first(row, ["cosine", "score", "similarity", "library_cosine"])) or 0.0
        shared = int(to_float(first(row, ["shared_bins", "shared_peaks", "shared", "library_shared"])) or 0)
        if score > best_score or (score == best_score and shared > best_shared):
            best_score = score
            best_shared = shared
            best_name = first(row, ["library_compound", "name", "compound_name", "annotation"])
            best_source = first(row, ["library", "source", "database", "library_file"])
    return best_name, best_score, best_shared, best_source


def has_standard(row: dict[str, str], standards: list[dict[str, str]]) -> tuple[bool, str]:
    name = norm(candidate_name(row))
    fid = norm(feature_id(row))
    for std in standards:
        std_text = " ".join(norm(v) for v in std.values())
        if fid and fid in std_text and "match" in std_text:
            return True, "same-method standard row matched by feature ID"
        if name and name in std_text and ("match" in std_text or "standard" in std_text):
            return True, "same-method standard row matched by name"
    return False, ""


def lookup_feature_or_name(
    row: dict[str, str],
    feature_index: dict[str, list[dict[str, str]]],
    name_index: dict[str, list[dict[str, str]]],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    rows.extend(feature_index.get(norm(feature_id(row)), []))
    rows.extend(name_index.get(norm(candidate_name(row)), []))
    rows.extend(name_index.get(candidate_family(row), []))
    seen: set[int] = set()
    unique: list[dict[str, str]] = []
    for item in rows:
        key = id(item)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def classify_row(
    row: dict[str, str],
    idx: int,
    indexes: dict[str, Any],
    step4: dict[str, Any],
    args: argparse.Namespace,
) -> dict[str, str]:
    fid = feature_id(row, idx)
    name = candidate_name(row)
    conservative = name
    family = candidate_family(row)
    evidence: list[str] = []
    conflicts: list[str] = []
    limitations: list[str] = []

    standard_ok, standard_note = has_standard(row, indexes["standards"])
    if standard_ok:
        evidence.append("same_method_standard")

    library_rows = lookup_feature_or_name(row, indexes["library_feature"], indexes["library_name"])
    lib_name, lib_score, lib_shared, lib_source = best_library(library_rows)
    if lib_score >= args.strong_library_cosine and lib_shared >= args.min_shared_fragments:
        evidence.append("strong_public_msms_library")
    elif lib_score >= args.screening_library_cosine and lib_shared >= args.min_shared_fragments:
        evidence.append("moderate_public_msms_library")

    sirius_rows = lookup_feature_or_name(row, indexes["sirius_feature"], indexes["sirius_name"])
    sirius_text = " | ".join("; ".join(item.values()) for item in sirius_rows[:2])
    if sirius_rows:
        if re.search(r"conflict|mismatch", sirius_text, re.I):
            conflicts.append("sirius_conflict")
        else:
            evidence.append("sirius_formula_or_class")

    pubchem_rows = lookup_feature_or_name(row, indexes["pubchem_feature"], indexes["pubchem_name"])
    pubchem_text = " | ".join("; ".join(item.values()) for item in pubchem_rows[:2])
    if pubchem_rows:
        evidence.append("pubchem_formula_or_external_index")

    literature_rows = lookup_feature_or_name(row, indexes["literature_feature"], indexes["literature_name"])
    if literature_rows:
        evidence.append("plant_literature_or_manual_target")

    network_rows = lookup_feature_or_name(row, indexes["network_feature"], indexes["network_name"])
    if network_rows:
        evidence.append("ms2_network_or_family")

    peakview_rows = lookup_feature_or_name(row, indexes["peakview_feature"], indexes["peakview_name"])
    peakview_text = " | ".join("; ".join(item.values()) for item in peakview_rows[:2])
    if peakview_rows:
        if re.search(r"fail|bad|coelution|blank.*yes|not.?aligned|off.?apex", peakview_text, re.I):
            conflicts.append("peakview_or_manual_peak_conflict")
        else:
            evidence.append("manual_peak_review")
    else:
        limitations.append("manual_peak_review_missing")

    dad_rows = lookup_feature_or_name(row, indexes["dad_feature"], indexes["dad_name"])
    if dad_rows:
        evidence.append("dad_pda_class_support")

    fragments = first(row, ["matched_fragments", "MS2 (m/z)", "top_ms2_fragments", "diagnostic_fragments"])
    fragment_count = len([x for x in re.split(r"[;,]\s*|\s+", fragments) if re.search(r"\d", x)])
    if fragment_count >= args.min_diagnostic_fragments:
        evidence.append("diagnostic_ms2_fragments")
    elif fragment_count > 0:
        evidence.append("limited_ms2_fragments")
        limitations.append("few_diagnostic_fragments")
    else:
        limitations.append("diagnostic_fragments_missing")

    step4_status = step4.get("overall_step4_status", "")
    if step4 and not step4.get("manuscript_main_allowed", False):
        limitations.append(f"step4_main_table_blocked:{step4_status}")

    unresolved = bool(re.search(r"isomer|unresolved|glycoside|hexoside|rutinoside|glucoside|pentoside", name, re.I))
    if unresolved:
        limitations.append("isomer_or_position_unresolved")

    if standard_ok:
        confidence = "MSI_Level_1_confirmed"
        wording = "confirmed"
    elif "strong_public_msms_library" in evidence and not conflicts:
        confidence = "MSI_Level_2_probable_structure"
        wording = "tentatively identified"
    elif "diagnostic_ms2_fragments" in evidence and (
        "sirius_formula_or_class" in evidence
        or "plant_literature_or_manual_target" in evidence
        or "moderate_public_msms_library" in evidence
    ) and not conflicts:
        confidence = "MSI_Level_2_3_tentative_annotation"
        wording = "tentatively annotated"
    elif "ms2_network_or_family" in evidence or "sirius_formula_or_class" in evidence or family:
        confidence = "MSI_Level_3_class_or_family"
        wording = "compound class / family"
        if unresolved and name:
            conservative = re.sub(r"\s*\(?position unresolved\)?", "", name, flags=re.I)
    elif first(row, ["precursor_mz", "m/z", "MS (m/z)", "Observed precursor m/z"]):
        confidence = "MSI_Level_4_feature_or_formula"
        wording = "unknown feature / formula candidate"
    else:
        confidence = "do_not_report"
        wording = "internal only"

    if conflicts:
        confidence = "conflict_review_only"
        wording = "review only"
    if step4 and not step4.get("annotation_allowed", True):
        confidence = "blocked_by_step4"
        wording = "do not annotate until Step 4 is fixed"

    main_candidate = confidence in {"MSI_Level_1_confirmed", "MSI_Level_2_probable_structure"} and not unresolved
    if step4 and not step4.get("manuscript_main_allowed", False):
        main_candidate = False

    out = dict(row)
    out.update(
        {
            "feature_id_evidence": fid,
            "step6_conservative_name": conservative,
            "step6_family_key": family,
            "step6_confidence_level": confidence,
            "step6_output_wording": wording,
            "step6_main_table_candidate": "yes" if main_candidate else "no",
            "step6_evidence_layers": ";".join(dict.fromkeys(evidence)),
            "step6_conflicts": ";".join(dict.fromkeys(conflicts)),
            "step6_limitations": ";".join(dict.fromkeys(limitations)),
            "best_library_name": lib_name,
            "best_library_score": f"{lib_score:.4f}" if lib_score else "",
            "best_library_shared_fragments": str(lib_shared) if lib_shared else "",
            "best_library_source": lib_source,
            "sirius_evidence_present": "yes" if sirius_rows else "no",
            "pubchem_evidence_present": "yes" if pubchem_rows else "no",
            "literature_or_manual_target_present": "yes" if literature_rows else "no",
            "network_evidence_present": "yes" if network_rows else "no",
            "standard_evidence_note": standard_note,
        }
    )
    return out


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a Step 6 evidence matrix from Step 5 candidates.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--step4-readiness", type=Path)
    parser.add_argument("--library-matches", type=Path)
    parser.add_argument("--sirius-summary", type=Path)
    parser.add_argument("--pubchem-table", type=Path)
    parser.add_argument("--literature-target-audit", type=Path)
    parser.add_argument("--network-nodes", type=Path)
    parser.add_argument("--standards", type=Path)
    parser.add_argument("--dad-pda", type=Path)
    parser.add_argument("--peakview-review", type=Path)
    parser.add_argument("--strong-library-cosine", type=float, default=0.85)
    parser.add_argument("--screening-library-cosine", type=float, default=0.70)
    parser.add_argument("--min-shared-fragments", type=int, default=3)
    parser.add_argument("--min-diagnostic-fragments", type=int, default=2)
    args = parser.parse_args()

    candidates = read_csv(args.candidates)
    data = {
        "library": read_csv(args.library_matches),
        "sirius": read_csv(args.sirius_summary),
        "pubchem": read_csv(args.pubchem_table),
        "literature": read_csv(args.literature_target_audit),
        "network": read_csv(args.network_nodes),
        "standards": read_csv(args.standards),
        "dad": read_csv(args.dad_pda),
        "peakview": read_csv(args.peakview_review),
    }
    indexes = {
        "library_feature": index_by_feature(data["library"]),
        "library_name": index_by_name(data["library"]),
        "sirius_feature": index_by_feature(data["sirius"]),
        "sirius_name": index_by_name(data["sirius"]),
        "pubchem_feature": index_by_feature(data["pubchem"]),
        "pubchem_name": index_by_name(data["pubchem"]),
        "literature_feature": index_by_feature(data["literature"]),
        "literature_name": index_by_name(data["literature"]),
        "network_feature": index_by_feature(data["network"]),
        "network_name": index_by_name(data["network"]),
        "standards": data["standards"],
        "dad_feature": index_by_feature(data["dad"]),
        "dad_name": index_by_name(data["dad"]),
        "peakview_feature": index_by_feature(data["peakview"]),
        "peakview_name": index_by_name(data["peakview"]),
    }
    step4 = read_json(args.step4_readiness)
    out_rows = [classify_row(row, idx, indexes, step4, args) for idx, row in enumerate(candidates)]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "step6_candidate_evidence_matrix.csv", out_rows)
    summary = {
        "candidate_rows": len(out_rows),
        "confidence_counts": dict(Counter(row["step6_confidence_level"] for row in out_rows)),
        "main_table_candidates": sum(1 for row in out_rows if row["step6_main_table_candidate"] == "yes"),
        "inputs": {
            "candidates": str(args.candidates),
            "step4_readiness": str(args.step4_readiness) if args.step4_readiness else "",
            "library_matches": str(args.library_matches) if args.library_matches else "",
            "sirius_summary": str(args.sirius_summary) if args.sirius_summary else "",
            "pubchem_table": str(args.pubchem_table) if args.pubchem_table else "",
            "literature_target_audit": str(args.literature_target_audit) if args.literature_target_audit else "",
            "network_nodes": str(args.network_nodes) if args.network_nodes else "",
            "standards": str(args.standards) if args.standards else "",
            "dad_pda": str(args.dad_pda) if args.dad_pda else "",
            "peakview_review": str(args.peakview_review) if args.peakview_review else "",
        },
    }
    (args.out_dir / "step6_candidate_evidence_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
