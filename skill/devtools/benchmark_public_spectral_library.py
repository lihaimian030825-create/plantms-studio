#!/usr/bin/env python3
"""Build compound-isolated public-spectrum splits and calibrate identity gates."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from annotation_name_utils import exact_name_requires_isomer_protection, family_key, normalize_name


SPLITS = ("development", "calibration", "blind")


def load_matcher(script: Path) -> Any:
    spec = importlib.util.spec_from_file_location("plantms_public_library_matcher", script)
    if spec is None or spec.loader is None:
        raise RuntimeError("matcher_module_load_failed")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = ["status"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def norm_name(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).split())


def stable_split(key: str) -> str:
    bucket = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) % len(SPLITS)
    return SPLITS[bucket]


def chemical_identity_key(record: dict[str, Any]) -> str:
    inchikey = str(record.get("inchikey") or record.get("library_inchikey") or "").strip().upper()
    if inchikey:
        return "inchikey:" + inchikey
    inchi = str(record.get("inchi", "")).strip()
    if inchi:
        return "inchi:" + inchi
    smiles = str(record.get("smiles", "")).strip()
    if smiles:
        return "smiles:" + smiles
    return "name:" + norm_name(str(record.get("name") or record.get("library_compound") or ""))


def mgf_record(record: dict[str, Any]) -> str:
    lines = [
        "BEGIN IONS",
        f"TITLE={record.get('name', '')}",
        f"NAME={record.get('name', '')}",
        f"PEPMASS={float(record.get('precursor_mz', 0.0)):.8f}",
        f"IONMODE={'POSITIVE' if record.get('polarity') == 'POS' else 'NEGATIVE' if record.get('polarity') == 'NEG' else ''}",
        f"FORMULA={record.get('formula', '')}",
        f"SMILES={record.get('smiles', '')}",
        f"INCHI={record.get('inchi', '')}",
        f"INCHIKEY={record.get('inchikey', '')}",
        f"SPECTRUMID={record.get('spectrum_id', '')}",
        f"ADDUCT={record.get('adduct', '')}",
        f"COLLISIONENERGY={record.get('collision_energy', '')}",
        f"INSTRUMENTTYPE={record.get('instrument_type', '')}",
        f"LICENSE={record.get('license', '')}",
        f"SOURCE={record.get('source', '')}",
    ]
    lines.extend(f"{mz:.8f} {intensity:.8f}" for mz, intensity in record.get("peaks") or [])
    lines.extend(["END IONS", ""])
    return "\n".join(lines)


def choose_references_and_query(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ordered = sorted(records, key=lambda row: (str(row.get("instrument_type", "")), str(row.get("spectrum_id", ""))))
    instrument_counts: dict[str, int] = defaultdict(int)
    for row in ordered:
        instrument_counts[str(row.get("instrument_type", ""))] += 1
    query = sorted(
        ordered,
        key=lambda row: (instrument_counts[str(row.get("instrument_type", ""))], str(row.get("spectrum_id", ""))),
    )[0]
    references = [row for row in ordered if row is not query]
    return references, query


def split_records(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        name_key = chemical_identity_key(record)
        adduct_key = re.sub(r"\s+", "", str(record.get("adduct", "")).upper())
        key = "|".join((name_key, str(record.get("polarity", "")), adduct_key))
        if key:
            groups[key].append(record)
    known_groups = sorted((key, value) for key, value in groups.items() if len(value) >= 2)
    unknown_records = [value[0] for key, value in sorted(groups.items()) if len(value) == 1]
    reference: list[dict[str, Any]] = []
    queries: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLITS}
    truth: list[dict[str, Any]] = []
    structure_names: dict[str, set[str]] = defaultdict(set)
    for record in records:
        structure_names[chemical_identity_key(record)].add(normalize_name(str(record.get("name", ""))))

    exact_groups = [item for item in known_groups if not exact_name_requires_isomer_protection(str(item[1][0].get("name", "")))]
    protected_groups = [item for item in known_groups if exact_name_requires_isomer_protection(str(item[1][0].get("name", "")))]
    global_index = 0
    for group_bucket in (exact_groups, protected_groups):
        for _bucket_index, (_group_key, group) in enumerate(group_bucket):
            references, query = choose_references_and_query(group)
            name_key = norm_name(str(query.get("name", "")))
            split = stable_split(_group_key)
            structure_key = chemical_identity_key(query)
            structure_name_ambiguous = len(structure_names.get(structure_key, set())) > 1
            name_requires_protection = exact_name_requires_isomer_protection(str(query.get("name", "")))
            reference.extend(references)
            feature_id = f"KNOWN_{split.upper()}_{global_index:04d}"
            query = dict(query)
            query["benchmark_feature_id"] = feature_id
            queries[split].append(query)
            truth.append({
                "feature_id": feature_id,
                "split": split,
                "expected_known": "yes",
                "exact_evaluable": "no" if name_requires_protection or structure_name_ambiguous else "yes",
                "true_name": str(query.get("name", "")),
                "true_name_normalized": name_key,
                "true_structure_key": structure_key,
                "structure_name_ambiguity": "yes" if structure_name_ambiguous else "no",
                "true_family": family_key(str(query.get("name", ""))),
                "query_accession": str(query.get("spectrum_id", "")),
                "reference_accession": ";".join(str(row.get("spectrum_id", "")) for row in references),
                "instrument_holdout": "yes" if all(query.get("instrument_type") != row.get("instrument_type") for row in references) else "no",
            })
            global_index += 1

    for index, query in enumerate(unknown_records):
        unknown_key = "|".join((norm_name(str(query.get("name", ""))), str(query.get("polarity", "")), re.sub(r"\s+", "", str(query.get("adduct", "")).upper())))
        split = stable_split("unknown|" + unknown_key)
        feature_id = f"UNKNOWN_{split.upper()}_{index:04d}"
        query = dict(query)
        query["benchmark_feature_id"] = feature_id
        queries[split].append(query)
        truth.append({
            "feature_id": feature_id,
            "split": split,
            "expected_known": "no",
            "exact_evaluable": "no",
            "true_name": str(query.get("name", "")),
            "true_name_normalized": norm_name(str(query.get("name", ""))),
            "true_structure_key": chemical_identity_key(query),
            "query_accession": str(query.get("spectrum_id", "")),
            "reference_accession": "",
            "instrument_holdout": "not_applicable",
        })
    return reference, queries, truth


def feature_rows(records: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for record in records:
        rows.append({
            "feature_id": str(record["benchmark_feature_id"]),
            "precursor_mz": f"{float(record['precursor_mz']):.8f}",
            "polarity": str(record.get("polarity", "")),
            "adduct": str(record.get("adduct", "")),
            "top_ms2_fragments": ";".join(f"{mz:.8f}:{intensity:.8f}" for mz, intensity in record.get("peaks") or []),
            "source_file": "public_spectrum_holdout",
        })
    return rows


def best_matches(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        feature_id = row.get("feature_id", "")
        score = float(row.get("cosine") or 0)
        if feature_id and (feature_id not in out or score > float(out[feature_id].get("cosine") or 0)):
            out[feature_id] = row
    return out


def evaluate(
    truth: list[dict[str, Any]],
    matches: dict[str, dict[str, str]],
    cosine: float,
    shared: int,
    margin: float,
) -> dict[str, Any]:
    counts = defaultdict(int)
    row_results: list[dict[str, Any]] = []
    for item in truth:
        feature_id = str(item["feature_id"])
        match = matches.get(feature_id)
        evidence_passes = bool(
            match
            and float(match.get("cosine") or 0) >= cosine
            and int(float(match.get("shared_bins") or 0)) >= shared
            and float(match.get("target_decoy_margin") or -1) >= margin
        )
        exact_blocked = bool(match and match.get("library_exact_name_blocked", "no") == "yes")
        passes = evidence_passes and not exact_blocked
        expected_known = item["expected_known"] == "yes"
        predicted = chemical_identity_key(match) if match and passes else ""
        predicted_name = normalize_name(str(match.get("library_compound", ""))) if match and passes else ""
        true_name = normalize_name(str(item.get("true_name") or item.get("true_name_normalized") or ""))
        exact_name_agrees = bool(predicted_name and predicted_name == true_name)
        exact_evaluable = item.get("exact_evaluable", "yes") == "yes"
        if expected_known and not exact_evaluable and evidence_passes:
            call = "known_isomer_protected"
        elif expected_known and not exact_evaluable:
            call = "known_isomer_rejected"
        elif expected_known and passes and predicted == item.get("true_structure_key", item["true_name_normalized"]) and exact_name_agrees:
            call = "known_exact_correct"
        elif expected_known and passes:
            call = "known_wrong_name"
        elif expected_known:
            call = "known_rejected"
        elif evidence_passes and exact_blocked:
            call = "unknown_isomer_ambiguity_protected"
        elif passes:
            call = "unknown_false_positive"
        else:
            call = "unknown_correctly_rejected"
        counts[call] += 1
        row_results.append({**item, "benchmark_call": call, "predicted_name": match.get("library_compound", "") if match and passes else "", "cosine": match.get("cosine", "") if match else "", "shared_fragments": match.get("shared_bins", "") if match else "", "target_decoy_margin": match.get("target_decoy_margin", "") if match else ""})
    correct = counts["known_exact_correct"]
    false_names = counts["known_wrong_name"] + counts["unknown_false_positive"]
    known_total = correct + counts["known_wrong_name"] + counts["known_rejected"]
    precision = correct / (correct + false_names) if correct + false_names else 0.0
    recall = correct / known_total if known_total else 0.0
    unknown_correct = counts["unknown_correctly_rejected"] + counts["unknown_isomer_ambiguity_protected"]
    unknown_total = counts["unknown_false_positive"] + unknown_correct
    unknown_rejection = unknown_correct / unknown_total if unknown_total else 0.0
    return {
        "counts": dict(counts),
        "precision": precision,
        "recall": recall,
        "unknown_rejection_rate": unknown_rejection,
        "rows": row_results,
    }


def calibrate(
    development_truth: list[dict[str, Any]],
    development_matches: dict[str, dict[str, str]],
    calibration_truth: list[dict[str, Any]],
    calibration_matches: dict[str, dict[str, str]],
    minimum_precision: float,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    candidates: list[tuple[tuple[float, float, int, float], dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for cosine in (0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
        for shared in (3, 4, 5, 6, 7, 8):
            for margin in (0.00, 0.05, 0.10, 0.15):
                development = evaluate(development_truth, development_matches, cosine, shared, margin)
                calibration = evaluate(calibration_truth, calibration_matches, cosine, shared, margin)
                qualifies = development["precision"] >= minimum_precision and calibration["precision"] >= minimum_precision
                mean_recall = (development["recall"] + calibration["recall"]) / 2.0
                rank = (1.0 if qualifies else 0.0, mean_recall, -shared, -cosine)
                candidates.append((rank, {"strong_library_min_cosine": cosine, "strong_library_min_shared_fragments": shared, "minimum_target_decoy_margin": margin}, development, calibration))
    candidates.sort(key=lambda item: item[0], reverse=True)
    _rank, thresholds, development, calibration = candidates[0]
    calibration_gate_passed = bool(_rank[0])
    thresholds.update({
        "schema_version": 1,
        "status": "calibrated_candidate_requires_blind_validation" if calibration_gate_passed else "blocked_no_threshold_meets_calibration_precision",
        "calibration_gate_passed": calibration_gate_passed,
        "minimum_calibration_precision": minimum_precision,
        "development_precision": development["precision"],
        "development_recall": development["recall"],
        "calibration_precision": calibration["precision"],
        "calibration_recall": calibration["recall"],
        "interpretation": "Thresholds had to satisfy the precision floor in both development and calibration splits; blind labels were not used for selection.",
    })
    return thresholds, development, calibration


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--minimum-calibration-precision", type=float, default=0.90)
    parser.add_argument("--minimum-blind-recall", type=float, default=0.25)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    matcher_script = SCRIPT_DIR / "match_public_mgf_library.py"
    matcher = load_matcher(matcher_script)
    spectra = matcher.parse_mgf(args.library, top_fragments=100, min_relative=0.0)
    reference, split_queries, truth = split_records(spectra)
    if len(reference) < 3:
        raise SystemExit("blocked_too_few_repeated_compounds_for_three_way_benchmark")

    reference_mgf = args.out_dir / "reference_library.mgf"
    reference_mgf.write_text("\n".join(mgf_record(row) for row in reference), encoding="utf-8", newline="\n")
    write_csv(args.out_dir / "benchmark_truth.csv", truth)
    split_matches: dict[str, dict[str, dict[str, str]]] = {}
    for split in SPLITS:
        split_dir = args.out_dir / split
        query_csv = split_dir / "query_features.csv"
        write_csv(query_csv, feature_rows(split_queries[split]))
        match_dir = split_dir / "broad_library_matching"
        command = [
            sys.executable, str(matcher_script), "--features", str(query_csv), "--libraries", str(reference_mgf),
            "--out-dir", str(match_dir), "--min-cosine", "0.0", "--min-shared", "1", "--top-matches-per-feature", "10",
            "--disable-decoy", "--identity-catalogs", str(args.library),
        ]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            raise SystemExit(f"benchmark_matcher_failed:{split}:{result.returncode}:{result.stderr[-500:]}")
        split_matches[split] = best_matches(read_csv(match_dir / "public_library_feature_matches.csv"))

    truth_by_split = {split: [row for row in truth if row["split"] == split] for split in SPLITS}
    thresholds, _development_gate, _calibration_gate = calibrate(
        truth_by_split["development"],
        split_matches["development"],
        truth_by_split["calibration"],
        split_matches["calibration"],
        args.minimum_calibration_precision,
    )
    results: dict[str, Any] = {}
    for split in SPLITS:
        evaluated = evaluate(
            truth_by_split[split], split_matches[split],
            float(thresholds["strong_library_min_cosine"]),
            int(thresholds["strong_library_min_shared_fragments"]),
            float(thresholds["minimum_target_decoy_margin"]),
        )
        results[split] = {key: value for key, value in evaluated.items() if key != "rows"}
        write_csv(args.out_dir / split / "benchmark_row_results.csv", evaluated["rows"])
    thresholds["blind_precision"] = results["blind"]["precision"]
    thresholds["blind_recall"] = results["blind"]["recall"]
    thresholds["blind_unknown_rejection_rate"] = results["blind"]["unknown_rejection_rate"]
    blind_pass = (
        bool(thresholds.get("calibration_gate_passed"))
        and
        results["blind"]["precision"] >= args.minimum_calibration_precision
        and results["blind"]["recall"] >= args.minimum_blind_recall
        and results["blind"]["counts"].get("known_exact_correct", 0) > 0
    )
    thresholds["minimum_blind_recall"] = args.minimum_blind_recall
    thresholds["status"] = "blind_validated_threshold_candidate" if blind_pass else "blocked_blind_validation_failed"
    threshold_path = args.out_dir / "calibrated_identity_thresholds.json"
    threshold_path.write_text(json.dumps(thresholds, ensure_ascii=True, indent=2), encoding="utf-8")
    manifest = {
        "status": "complete_public_spectral_layer_blind_benchmark" if blind_pass else "blocked_public_spectral_layer_blind_benchmark",
        "source_library": str(args.library),
        "source_spectra": len(spectra),
        "repeated_compound_mode_adduct_groups": sum(row.get("expected_known") == "yes" for row in truth),
        "reference_spectra": len(reference),
        "query_counts": {split: len(split_queries[split]) for split in SPLITS},
        "truth_counts": {split: len(truth_by_split[split]) for split in SPLITS},
        "thresholds": thresholds,
        "results": results,
        "limitations": [
            "This benchmark validates spectral matching and unknown rejection only.",
            "It does not validate raw conversion, chromatographic peak detection, RT linkage, blanks, QC, or Level 1 identity.",
            "Compounds, not individual spectra, are isolated across development/calibration/blind query splits.",
        ],
        "outputs": {"truth": str(args.out_dir / "benchmark_truth.csv"), "reference_library": str(reference_mgf), "thresholds": str(threshold_path)},
    }
    (args.out_dir / "public_spectral_benchmark_report.json").write_text(json.dumps(manifest, ensure_ascii=True, indent=2), encoding="utf-8")
    write_csv(
        args.out_dir / "public_spectral_benchmark_summary.csv",
        [{"split": split, **results[split]} for split in SPLITS],
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0 if blind_pass else 2


if __name__ == "__main__":
    raise SystemExit(main())
