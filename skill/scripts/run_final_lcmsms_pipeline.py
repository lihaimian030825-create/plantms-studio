#!/usr/bin/env python3
"""Run the final feature-first LC-MS/MS qualitative pipeline.

This orchestrator exists to solve the skill-level failure mode where individual
scripts work but the analysis does not execute as a connected evidence chain.
It enforces feature-first screening, MS1/MS2 same-peak linkage, isotope/adduct
grouping, strict-candidate refinement, and a unified master evidence table.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
RESOURCES = SKILL_DIR / "resources"
REFERENCES = SKILL_DIR / "references"
EXPECTED_EXTERNAL_TOOL_ROUTES = {
    "ProteoWizard",
    "SIRIUS",
    "MZmine",
    "PeakView/SCIEX OS/Analyst",
}
MANUAL_TARGET_FILENAME_TOKENS = {
    "manual",
    "senior",
    "screenshot",
    "supervisor",
    "user_target",
    "visible_target",
    "reference_identification",
}
MANUAL_TARGET_EXCLUDE_TOKENS = {
    "audit",
    "backsearch",
    "beyond_manual",
    "candidate_evidence",
    "comparison",
    "coverage",
    "curation",
    "false_negative",
    "final",
    "high_recall",
    "merged",
    "score",
    "summary",
}
TARGET_NAME_COLUMNS = {
    "compound",
    "paper_compound",
    "reference_name",
    "compound_or_family",
    "annotation",
    "name",
}
TARGET_MZ_COLUMNS = {
    "target_mz",
    "target_precursor_mz",
    "precursor_mz",
    "expected_mz",
    "reference_observed_mz",
}
FINAL_MASTER_REQUIRED_FIELDS = {
    "feature_id",
    "feature_group_id",
    "representative_feature_id",
    "rt_min",
    "precursor_mz",
    "adduct",
    "initial_annotation",
    "top_ms2_fragments",
    "same_peak_status",
    "refined_compound_name",
    "top3_ms2_fragments",
    "diagnostic_fragment_hits",
    "library_match_name",
    "library_cosine",
    "library_name_agreement",
    "literature_call",
    "sirius_formula",
    "peak_review_status",
    "manuscript_tier",
    "blockers",
    "missing_standard",
    "missing_blank_qc",
    "missing_dad_pda",
    "missing_vendor_xic",
    "isomer_unresolved",
    "paper_gap_summary",
    "blank_qc_gate_action",
    "substance_reference_status",
    "substance_reference_sources",
    "substance_pubchem_cid",
    "substance_pubchem_url",
    "substance_library_reference_status",
    "substance_literature_evidence_status",
    "substance_literature_match_status",
    "substance_literature_name_relation",
    "substance_literature_doi",
    "substance_literature_title",
    "substance_literature_fulltext_url",
    "substance_literature_source_location",
    "substance_literature_table_id",
    "substance_literature_table_row_index",
    "substance_literature_reference_precursor_mz",
    "substance_literature_precursor_precision_class",
    "substance_literature_precursor_cell_raw",
    "substance_literature_precursor_precision_gate",
    "substance_literature_matched_fragments",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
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


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def require_file(path: Path, label: str) -> None:
    if not path.exists() or path.stat().st_size == 0:
        raise SystemExit(f"blocked_missing_{label}: {path}")


def publish_final_master(source: Path, destination: Path) -> list[dict[str, str]]:
    rows = read_csv(source)
    headers = set(csv_header(source))
    missing = sorted(FINAL_MASTER_REQUIRED_FIELDS - headers)
    if missing:
        raise SystemExit("blocked_final_master_schema_missing:" + ",".join(missing))
    write_csv(destination, rows)
    require_file(destination, "final_master_evidence_table")
    return rows


def csv_header(path: Path) -> list[str]:
    try:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            reader = csv.reader(handle)
            return [str(item).strip() for item in next(reader, [])]
    except Exception:
        return []


def looks_like_manual_target_csv(path: Path) -> bool:
    name = path.name.lower()
    if path.suffix.lower() != ".csv":
        return False
    if not any(token in name for token in MANUAL_TARGET_FILENAME_TOKENS):
        return False
    if any(token in name for token in MANUAL_TARGET_EXCLUDE_TOKENS):
        return False
    headers = {item.lower().strip() for item in csv_header(path)}
    return bool(headers & TARGET_NAME_COLUMNS) and bool(headers & TARGET_MZ_COLUMNS)


def discover_manual_target_inputs(analysis_dir: Path, out_dir: Path) -> list[Path]:
    if not analysis_dir.exists():
        return []
    out_resolved = out_dir.resolve() if out_dir.exists() else out_dir
    candidates: list[Path] = []
    for path in analysis_dir.rglob("*.csv"):
        try:
            resolved = path.resolve()
        except Exception:
            resolved = path
        try:
            if out_resolved in resolved.parents:
                continue
        except Exception:
            pass
        if looks_like_manual_target_csv(path) and read_csv(path):
            candidates.append(path)
    return sorted(set(candidates), key=lambda item: str(item).lower())


def merge_discovered_manual_targets(paths: list[Path], out_dir: Path) -> Path:
    if len(paths) == 1:
        return paths[0]
    labels = [f"auto_manual_{idx:04d}" for idx, _path in enumerate(paths, start=1)]
    return merge_csv_rows(
        paths,
        out_dir / "00_auto_detected_manual_targets" / "manual_targets_auto_detected_union.csv",
        labels,
    )


def resolved_path_text(path_text: str) -> str:
    try:
        return str(Path(path_text).expanduser().resolve()).lower()
    except Exception:
        return str(path_text).lower()


def validate_agent_state(path: Path, entry_gate_manifest: Path) -> dict[str, Any]:
    require_file(path, "lcmsms_agent_state")
    state = read_json(path)
    if state.get("status") != "entry_gate_passed_ready_for_conversion" or state.get("continue_allowed") is not True:
        raise SystemExit(f"blocked_lcmsms_agent_state_not_ready: {path}")
    state_manifest = str(state.get("entry_gate_manifest") or "")
    if not state_manifest or resolved_path_text(state_manifest) != str(entry_gate_manifest.expanduser().resolve()).lower():
        raise SystemExit(
            f"blocked_agent_state_entry_manifest_mismatch: state={state_manifest}; supplied={entry_gate_manifest}"
        )
    metadata = state.get("sample_metadata") or {}
    missing = [
        key
        for key in ["plant_code", "plant_part_code", "flower_state", "polarity", "structured_sample_label"]
        if not metadata.get(key)
    ]
    if missing:
        raise SystemExit("blocked_lcmsms_agent_state_incomplete_metadata:" + ",".join(missing))
    return state


def validate_entry_gate_manifest(path: Path, expected_polarity: str, raw_file: Path, *, allow_screening: bool = False) -> dict[str, Any]:
    require_file(path, "strict_entry_gate_manifest")
    require_file(raw_file, "raw_file")
    manifest = read_json(path)
    if manifest.get("status") != "pass" or manifest.get("continue_allowed") is not True:
        raise SystemExit(f"blocked_strict_entry_gate_not_passed: {path}")
    manifest_raw = str(manifest.get("raw_file") or "")
    if resolved_path_text(manifest_raw) != str(raw_file.expanduser().resolve()).lower():
        raise SystemExit(f"blocked_entry_gate_raw_file_mismatch: gate={manifest_raw}; pipeline={raw_file}")

    route = manifest.get("route") or {}
    if route.get("analysis_profile") == "group_ms_match" and not allow_screening:
        raise SystemExit("blocked_screening_only_gate_for_full_evidence")
    required_route_values = {
        "plant_or_sample_prefix": route.get("parsed_plant_prefix"),
        "plant_part": route.get("parsed_plant_part"),
        "flower_or_nonflower_state": route.get("parsed_flower_state"),
        "polarity": route.get("parsed_polarity") or route.get("polarity_from_raw"),
    }
    missing = [name for name, value in required_route_values.items() if not value]
    if missing:
        raise SystemExit("blocked_strict_entry_gate_incomplete_route:" + ",".join(missing))

    route_polarity = str(required_route_values["polarity"]).upper()
    if route_polarity != expected_polarity:
        raise SystemExit(
            f"blocked_entry_gate_polarity_conflict: gate={route_polarity}; pipeline={expected_polarity}"
        )
    return manifest


def resolve_analysis_route_path(analysis_dir: Path, entry_gate_manifest: Path) -> Path:
    candidates = [
        analysis_dir / "analysis_route.json",
        entry_gate_manifest.parent / "analysis_route.json",
        entry_gate_manifest.parent / "route_inference" / "analysis_route.json",
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    return candidates[0]


def artifact_status(path: Path | None, *, required: bool) -> dict[str, Any]:
    if path is None:
        return {
            "path": "",
            "required": required,
            "status": "blocked_missing_artifact" if required else "not_used_optional",
            "row_count": "not_count_applicable",
            "blocking_reason": "path_not_supplied" if required else "",
        }
    if not path.exists() or path.stat().st_size == 0:
        return {
            "path": str(path),
            "required": required,
            "status": "blocked_missing_artifact" if required else "not_used_optional",
            "row_count": "not_count_applicable",
            "blocking_reason": "file_missing_or_empty" if required else "",
        }
    row_count: str | int = "not_count_applicable"
    if path.suffix.lower() == ".csv":
        try:
            row_count = len(read_csv(path))
        except Exception:
            row_count = "csv_read_failed"
    return {
        "path": str(path),
        "required": required,
        "status": "complete",
        "row_count": row_count,
        "blocking_reason": "",
    }


def build_landing_ledger(items: list[tuple[str, Path | None, bool]]) -> list[dict[str, Any]]:
    ledger: list[dict[str, Any]] = []
    for step_name, path, required in items:
        record = {"step_name": step_name}
        record.update(artifact_status(path, required=required))
        ledger.append(record)
    return ledger


def collect_external_tool_landing_blockers(ledger_path: Path, *, peakview_required: bool) -> list[dict[str, str]]:
    if not ledger_path.exists() or ledger_path.stat().st_size == 0:
        return [
            {
                "tool_route": "external_tool_landing",
                "status": "blocked_missing_artifact",
                "blocking_reason": f"external_tool_landing_ledger_missing:{ledger_path}",
            }
        ]
    rows = read_csv(ledger_path)
    by_route = {row.get("tool_route", ""): row for row in rows}
    blockers: list[dict[str, str]] = []
    for route in sorted(EXPECTED_EXTERNAL_TOOL_ROUTES):
        row = by_route.get(route)
        if not row:
            blockers.append(
                {
                    "tool_route": route,
                    "status": "blocked_missing_artifact",
                    "blocking_reason": "route_row_missing_from_external_tool_landing_ledger",
                }
            )
            continue
        artifacts = [item for item in str(row.get("evidence_artifacts", "")).split("; ") if item.strip()]
        if not artifacts:
            blockers.append(
                {
                    "tool_route": route,
                    "status": "blocked_missing_artifact",
                    "blocking_reason": "route_row_has_no_evidence_artifacts",
                }
            )
    proteowizard = by_route.get("ProteoWizard", {})
    if str(proteowizard.get("landing_status", "")).startswith("blocked"):
        blockers.append(
            {
                "tool_route": "ProteoWizard",
                "status": str(proteowizard.get("landing_status", "")),
                "blocking_reason": "ProteoWizard conversion/QA route is required for raw-file final reporting.",
            }
        )
    peakview = by_route.get("PeakView/SCIEX OS/Analyst", {})
    if peakview_required and peakview.get("landing_status") != "complete":
        blockers.append(
            {
                "tool_route": "PeakView/SCIEX OS/Analyst",
                "status": str(peakview.get("landing_status", "missing")),
                "blocking_reason": "PeakView was required, but candidate-level vendor/manual evidence is not complete.",
            }
        )
    return blockers


def run_step(command: list[str], out_dir: Path, label: str) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / f"{label}.log"
    started = time.perf_counter()
    print(json.dumps({"event": "step_started", "step": label}), flush=True)
    completed = subprocess.run(command, text=True, capture_output=True)
    duration = round(time.perf_counter() - started, 3)
    log.write_text(
        "COMMAND:\n" + " ".join(command) + "\n\nSTDOUT:\n" + completed.stdout + "\n\nSTDERR:\n" + completed.stderr,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        raise SystemExit(f"blocked_step_failed:{label}; see {log}")
    print(json.dumps({"event": "step_completed", "step": label, "duration_seconds": duration}), flush=True)
    return {"step": label, "status": "pass", "command": command, "log": str(log), "duration_seconds": duration}


def run_postflight(command: list[str], log: Path) -> dict[str, Any]:
    log.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(command, text=True, capture_output=True)
    log.write_text(
        "COMMAND:\n" + " ".join(command) + "\n\nSTDOUT:\n" + completed.stdout + "\n\nSTDERR:\n" + completed.stderr,
        encoding="utf-8",
    )
    return {"command": command, "returncode": completed.returncode, "log": str(log)}


def run_optional_tool_retries(
    enabled: bool, command: list[str], log: Path, status_path: Path,
) -> dict[str, Any]:
    """Keep diagnostic retry sweeps out of normal result generation."""
    if enabled:
        return run_postflight(command, log)
    status = {
        "status": "not_requested_optional",
        "executed": False,
        "attempts": [],
        "reason": "Tool retry sweeps require --postflight-tool-retries or a separate diagnostic run.",
    }
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    return {"command": command, "returncode": None, "log": "", **status}


def first(row: dict[str, str], names: list[str]) -> str:
    lower = {key.lower().strip(): key for key in row}
    for name in names:
        if row.get(name) not in ("", None):
            return str(row[name])
        key = lower.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key])
    return ""


def index_by(rows: list[dict[str, str]], names: list[str]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        key = first(row, names)
        if key and key not in out:
            out[key] = row
    return out


def build_master_table(
    feature_rows: list[dict[str, str]],
    same_peak_rows: list[dict[str, str]],
    group_rows: list[dict[str, str]],
    refined_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    same_by_id = index_by(same_peak_rows, ["candidate_peak_id", "feature_id"])
    group_by_id = index_by(group_rows, ["feature_id"])
    refined_by_id = index_by(refined_rows, ["candidate_peak_id", "feature_id"])

    out: list[dict[str, Any]] = []
    for row in feature_rows:
        fid = first(row, ["feature_id", "candidate_peak_id"])
        same = same_by_id.get(fid, {})
        group = group_by_id.get(fid, {})
        refined = refined_by_id.get(fid, {})
        out.append(
            {
                "feature_id": fid,
                "feature_group_id": first(group, ["feature_group_id"]),
                "representative_feature_id": first(group, ["representative_feature_id"]),
                "dedup_action": first(group, ["dedup_action"]),
                "rt_min": first(row, ["rt_min", "candidate_rt_min"]),
                "precursor_mz": first(row, ["precursor_mz", "candidate_mz"]),
                "adduct": first(row, ["adduct"]),
                "ion_mode": first(row, ["ion_mode"]),
                "initial_annotation": first(row, ["candidate_annotations", "annotation"]),
                "top_ms2_fragments": first(row, ["top_ms2_fragments"]),
                "screening_evidence": first(row, ["screening_evidence"]),
                "same_peak_status": first(same, ["same_peak_status"]) or "not_audited",
                "same_peak_reason": first(same, ["reason"]),
                "best_feature_id": first(same, ["best_feature_id"]),
                "feature_ppm": first(same, ["feature_ppm"]),
                "feature_rt_delta_min": first(same, ["feature_rt_delta_min"]),
                "linked_fragment_count": first(same, ["linked_fragment_count"]),
                "refined_compound_name": first(refined, ["refined_compound_name"]),
                "top3_ms2_fragments": first(refined, ["top3_ms2_fragments"]),
                "diagnostic_fragment_hits": first(refined, ["diagnostic_fragment_hits"]),
                "library_match_name": first(refined, ["library_match_name"]),
                "library_cosine": first(refined, ["library_cosine"]),
                "library_shared_bins": first(refined, ["library_shared_bins"]),
                "library_name_agreement": first(refined, ["library_name_agreement"]),
                "literature_call": first(refined, ["literature_call"]),
                "sirius_formula": first(refined, ["sirius_formula"]),
                "peak_review_status": first(refined, ["peak_review_status"]),
                "manuscript_tier": first(refined, ["manuscript_tier"]) or "not_refined_not_strict_same_peak",
                "blockers": first(refined, ["blockers"]),
            }
        )
    return out


def count_values(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row.get(key, "") or "blank")
        counts[value] = counts.get(value, 0) + 1
    return counts


def build_peak_evidence_closure(
    *,
    candidate_count: int,
    peak_evidence: Path | None,
    eic_summary: Path | None,
    peakview_review: Path | None,
) -> dict[str, Any]:
    blockers: list[str] = []
    warnings: list[str] = []
    peak_rows = read_csv(peak_evidence) if peak_evidence else []
    pass_rows = sum(1 for row in peak_rows if first(row, ["peak_evidence_status"]) == "peak_evidence_pass")
    review_rows = sum(1 for row in peak_rows if first(row, ["peak_evidence_status"]) == "usable_but_needs_manual_review")
    demote_rows = sum(1 for row in peak_rows if first(row, ["peak_evidence_status"]) == "review_or_demote")
    if not peak_evidence or not peak_evidence.exists():
        blockers.append("blocked_missing_candidate_level_eic_or_peakview_evidence")
    elif len(peak_rows) < candidate_count:
        blockers.append("blocked_peak_evidence_does_not_cover_all_candidate_rows")

    eic_payload = read_json(eic_summary) if eic_summary and eic_summary.exists() else {}
    if eic_summary:
        processed = int(eic_payload.get("features_processed", 0) or 0)
        images = int(eic_payload.get("images_written", 0) or 0)
        if processed < candidate_count:
            blockers.append("blocked_eic_processed_fewer_rows_than_candidate_table")
        if images < candidate_count:
            warnings.append("warn_eic_images_not_written_for_all_candidates")

    route = "peakview_manual_review" if peakview_review else "mzml_targeted_eic_surrogate" if eic_summary else "missing"
    return {
        "candidate_count": candidate_count,
        "peak_evidence_rows": len(peak_rows),
        "peak_evidence_pass_rows": pass_rows,
        "peak_evidence_review_rows": review_rows,
        "peak_evidence_demote_rows": demote_rows,
        "route": route,
        "peak_evidence": str(peak_evidence) if peak_evidence else "",
        "eic_summary": str(eic_summary) if eic_summary else "",
        "peakview_review": str(peakview_review) if peakview_review else "",
        "blockers": blockers,
        "warnings": warnings,
        "candidate_level_peak_evidence_complete": not blockers,
        "vendor_peakview_complete": bool(peakview_review and peakview_review.exists()),
        "mzml_eic_surrogate_used": bool(eic_summary and eic_summary.exists() and not peakview_review),
    }


def to_float(value: str | None) -> float | None:
    if value in (None, "", "NA", "N/A", "-"):
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def target_name(row: dict[str, str]) -> str:
    return first(row, ["compound", "paper_compound", "reference_name", "compound_or_family", "annotation", "name"])


def target_mz(row: dict[str, str]) -> float | None:
    return to_float(first(row, ["target_mz", "target_precursor_mz", "precursor_mz", "expected_mz", "reference_observed_mz"]))


def target_rt(row: dict[str, str]) -> float | None:
    return to_float(first(row, ["target_rt_min", "target_rt", "rt_min", "reference_rt", "RT (min)"]))


def target_identity_key(row: dict[str, str], fallback_prefix: str = "target") -> str:
    """Return a collision-resistant key for one target compound/mz row.

    Literature target tables can use a shared source/group id for many compounds
    (for example a citrus phenolic package).  The final pipeline must not index
    those rows by group id alone, or one recovered raw feature can be copied to
    every compound in the group.
    """
    tid = first(row, ["target_id", "source_id", "id"]) or fallback_prefix
    name = target_name(row).lower().strip()
    mz_text = first(row, ["target_mz", "target_precursor_mz", "precursor_mz", "expected_mz", "reference_observed_mz"])
    mz_value = to_float(mz_text)
    mz = f"{mz_value:.6f}" if mz_value is not None else mz_text
    return "|".join([tid, name, mz])


def merge_csv_rows(paths: list[Path], out_path: Path, source_labels: list[str]) -> Path:
    rows: list[dict[str, Any]] = []
    for path, label in zip(paths, source_labels):
        for idx, row in enumerate(read_csv(path), start=1):
            merged = dict(row)
            if not first(merged, ["target_id", "source_id", "id"]):
                merged["target_id"] = f"{label}_{idx:04d}"
            merged["target_source_file"] = str(path)
            merged["target_source_layer"] = label
            rows.append(merged)
    write_csv(out_path, rows)
    require_file(out_path, "target_union")
    return out_path


def build_manual_target_false_negative_audit(
    *,
    manual_targets: list[dict[str, str]],
    target_backsearch_rows: list[dict[str, str]],
    master_rows: list[dict[str, Any]],
    ppm: float,
    rt_tolerance_min: float,
) -> list[dict[str, Any]]:
    raw_by_id = {target_identity_key(row, f"raw_{idx:04d}"): row for idx, row in enumerate(target_backsearch_rows, start=1)}
    out: list[dict[str, Any]] = []
    recovered_calls = {
        "target_found_raw_exact",
        "target_same_family_unresolved",
        "target_raw_found_diagnostic_ms2_name_unresolved",
        "target_found_rt_shift_review",
        "target_same_mz_name_conflict",
        "target_ms1_ms2_without_diagnostic",
        "target_ms1_only_no_diagnostic_ms2",
    }
    for idx, target in enumerate(manual_targets, start=1):
        tid = first(target, ["target_id", "source_id", "id"]) or f"manual_{idx:04d}"
        name = target_name(target)
        mz = target_mz(target)
        rt = target_rt(target)
        raw = raw_by_id.get(target_identity_key(target, tid), {})
        raw_call = first(raw, ["target_backsearch_call"])
        raw_best_rt = to_float(first(raw, ["best_rt_min"]))
        hits: list[dict[str, Any]] = []
        for row in master_rows:
            fmz = to_float(first(row, ["precursor_mz", "candidate_mz"]))
            frt = to_float(first(row, ["rt_min", "candidate_rt_min"]))
            if mz is None or fmz is None:
                continue
            if abs(ppm_error(fmz, mz)) > ppm:
                continue
            rt_candidates = [value for value in [rt, raw_best_rt] if value is not None]
            rt_delta = min((abs(frt - value) for value in rt_candidates), default=0.0) if frt is not None else 0.0
            if rt_candidates and frt is not None and rt_delta > rt_tolerance_min:
                continue
            hits.append(row)
        if hits:
            call = "manual_target_present_in_final_master"
            target_text = target_name(target).lower()
            hit_texts = [
                " | ".join(
                    [
                        first(hit, ["initial_annotation"]),
                        first(hit, ["refined_compound_name"]),
                        first(hit, ["library_match_name"]),
                        first(hit, ["literature_call"]),
                    ]
                ).lower()
                for hit in hits
            ]
            if target_text and not any(target_text in text for text in hit_texts):
                call = "manual_target_present_but_not_named"
        elif raw_call in recovered_calls:
            call = "manual_target_raw_recovered_but_missing_from_final_master"
        else:
            call = "manual_target_not_recovered_from_raw"
        out.append(
            {
                "target_id": tid,
                "compound": name,
                "target_mz": f"{mz:.6f}" if mz is not None else "",
                "target_rt_min": f"{rt:.4f}" if rt is not None else "",
                "raw_backsearch_call": raw_call,
                "raw_best_feature_id": first(raw, ["best_feature_id"]),
                "raw_best_mz": first(raw, ["best_mz"]),
                "raw_ppm_error": first(raw, ["ppm_error"]),
                "raw_best_rt_min": first(raw, ["best_rt_min"]),
                "raw_rt_delta_min": first(raw, ["rt_delta_min"]),
                "final_master_hit_count": len(hits),
                "final_manual_coverage_call": call,
                "final_feature_ids": ";".join(first(hit, ["feature_id"]) for hit in hits),
                "final_tiers": ";".join(first(hit, ["manuscript_tier"]) for hit in hits),
            }
        )
    return out


def append_manual_target_recovery_rows(
    *,
    master_rows: list[dict[str, Any]],
    manual_targets: list[dict[str, str]],
    target_backsearch_rows: list[dict[str, str]],
    ppm: float,
    rt_tolerance_min: float,
    feature_id_prefix: str = "MANUAL_RECOVERY",
    screening_label: str = "manual_target_backsearch",
) -> list[dict[str, Any]]:
    raw_by_id = {target_identity_key(row, f"raw_{idx:04d}"): row for idx, row in enumerate(target_backsearch_rows, start=1)}
    recovered_calls = {
        "target_found_raw_exact",
        "target_same_family_unresolved",
        "target_raw_found_diagnostic_ms2_name_unresolved",
        "target_found_rt_shift_review",
        "target_same_mz_name_conflict",
        "target_ms1_ms2_without_diagnostic",
        "target_ms1_only_no_diagnostic_ms2",
    }
    appended = list(master_rows)
    for idx, target in enumerate(manual_targets, start=1):
        tid = first(target, ["target_id", "source_id", "id"]) or f"manual_{idx:04d}"
        raw = raw_by_id.get(target_identity_key(target, tid), {})
        raw_call = first(raw, ["target_backsearch_call"])
        if raw_call not in recovered_calls:
            continue
        mz = target_mz(target)
        target_rt_value = target_rt(target)
        raw_rt_value = to_float(first(raw, ["best_rt_min"]))
        already_present = False
        for row in appended:
            fmz = to_float(first(row, ["precursor_mz", "candidate_mz"]))
            frt = to_float(first(row, ["rt_min", "candidate_rt_min"]))
            if mz is None or fmz is None or abs(ppm_error(fmz, mz)) > ppm:
                continue
            rt_candidates = [value for value in [target_rt_value, raw_rt_value] if value is not None]
            rt_delta = min((abs(frt - value) for value in rt_candidates), default=0.0) if frt is not None else 0.0
            name_text = " | ".join(
                str(first(row, ["initial_annotation", "refined_compound_name", "library_match_name", "literature_call"]))
                for _ in [0]
            ).lower()
            if rt_candidates and frt is not None and rt_delta > rt_tolerance_min:
                continue
            if target_name(target).lower() in name_text:
                already_present = True
                break
        if already_present:
            continue
        rt_for_row = raw_rt_value if raw_rt_value is not None else target_rt_value
        mz_for_row = to_float(first(raw, ["best_mz"])) or mz
        rt_delta_text = first(raw, ["rt_delta_min"])
        blockers = ["manual_target_recovery_requires_feature_same_peak_peakview_review"]
        if raw_call == "target_found_rt_shift_review":
            blockers.append("manual_target_rt_shift_review")
        if raw_call in {"target_ms1_ms2_without_diagnostic", "target_ms1_only_no_diagnostic_ms2", "target_same_mz_name_conflict"}:
            blockers.append("manual_target_evidence_conflict_or_weak")
        appended.append(
            {
                "feature_id": f"{feature_id_prefix}_{target_identity_key(target, tid).replace('|', '_')}",
                "feature_group_id": "",
                "representative_feature_id": first(raw, ["best_feature_id"]),
                "dedup_action": "manual_target_recovery_review",
                "rt_min": f"{rt_for_row:.4f}" if rt_for_row is not None else "",
                "precursor_mz": f"{mz_for_row:.6f}" if mz_for_row is not None else "",
                "adduct": first(target, ["adduct"]) or "[M-H]-",
                "ion_mode": first(target, ["polarity", "ion_mode"]) or "",
                "initial_annotation": target_name(target),
                "top_ms2_fragments": first(raw, ["best_top_ms2_fragments"]),
                "screening_evidence": screening_label + ":" + raw_call,
                "same_peak_status": screening_label + "_review",
                "same_peak_reason": raw_call,
                "best_feature_id": first(raw, ["best_feature_id"]),
                "feature_ppm": first(raw, ["ppm_error"]),
                "feature_rt_delta_min": rt_delta_text,
                "linked_fragment_count": "",
                "refined_compound_name": target_name(target),
                "top3_ms2_fragments": "",
                "diagnostic_fragment_hits": first(raw, ["diagnostic_hits"]),
                "library_match_name": "",
                "library_cosine": "",
                "library_shared_bins": "",
                "library_name_agreement": "",
                "literature_call": raw_call,
                "sirius_formula": "",
                "peak_review_status": screening_label + "_needs_peakview_or_eic_review",
                "manuscript_tier": "high_priority_manual_or_peakview_review",
                "blockers": ";".join(blockers),
                "historical_target_present": "yes",
                "historical_target_name": target_name(target),
                "historical_target_call": raw_call,
                "historical_target_evidence_level": (
                    "ms1_rt_ms2_diagnostic"
                    if raw_call
                    in {
                        "target_found_raw_exact",
                        "target_same_family_unresolved",
                        "target_raw_found_diagnostic_ms2_name_unresolved",
                    }
                    else "review_or_weak"
                ),
            }
        )
    return appended


def append_targeted_eic_rescue_rows(
    master_rows: list[dict[str, Any]], rescue_rows: list[dict[str, str]]
) -> list[dict[str, Any]]:
    """Land feature-detector misses as review rows without inventing a strict MS2 link."""
    appended = list(master_rows)
    existing_ids = {first(row, ["feature_id"]) for row in appended}
    for rescue in rescue_rows:
        feature_id = first(rescue, ["feature_id"])
        if not feature_id or feature_id in existing_ids:
            continue
        same_peak_status = first(rescue, ["same_peak_status"])
        blockers = ["targeted_eic_rescue_not_strict_openms_feature"]
        if same_peak_status == "targeted_eic_peak_present_ms2_not_linked_review":
            blockers.append("same_rt_ms2_link_not_verified")
        appended.append(
            {
                "feature_id": feature_id,
                "feature_group_id": "",
                "representative_feature_id": "",
                "dedup_action": "targeted_eic_rescue_review",
                "rt_min": first(rescue, ["rt_min", "expected_rt_min"]),
                "precursor_mz": first(rescue, ["precursor_mz", "mz"]),
                "adduct": "",
                "ion_mode": "",
                "initial_annotation": first(rescue, ["initial_annotation", "compound"]),
                "top_ms2_fragments": first(rescue, ["top_ms2_fragments"]),
                "screening_evidence": "targeted_eic_rescue:" + first(rescue, ["raw_backsearch_call"]),
                "same_peak_status": same_peak_status,
                "same_peak_reason": first(rescue, ["same_peak_reason"]),
                "best_feature_id": "",
                "feature_ppm": "",
                "feature_rt_delta_min": "",
                "linked_fragment_count": "",
                "refined_compound_name": first(rescue, ["initial_annotation", "compound"]),
                "top3_ms2_fragments": "",
                "diagnostic_fragment_hits": "",
                "library_match_name": "",
                "library_cosine": "",
                "library_shared_bins": "",
                "library_name_agreement": "",
                "literature_call": first(rescue, ["raw_backsearch_call"]),
                "sirius_formula": "",
                "peak_review_status": first(rescue, ["eic_local_peak_status"]),
                "eic_local_peak_status": first(rescue, ["eic_local_peak_status"]),
                "eic_snr": first(rescue, ["eic_snr"]),
                "manuscript_tier": "supplementary_targeted_eic_review",
                "blockers": ";".join(blockers),
                "historical_target_present": "yes",
                "historical_target_name": first(rescue, ["initial_annotation", "compound"]),
                "historical_target_call": first(rescue, ["raw_backsearch_call"]),
                "historical_target_evidence_level": "targeted_eic_review",
            }
        )
        existing_ids.add(feature_id)
    return appended


def main() -> int:
    parser = argparse.ArgumentParser(description="Run final feature-first LC-MS/MS qualitative pipeline.")
    parser.add_argument("--analysis-dir", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument(
        "--agent-state",
        required=True,
        type=Path,
        help="lcmsms_agent_state.json produced by run_lcmsms_analysis_agent.py.",
    )
    parser.add_argument(
        "--entry-gate-manifest",
        required=True,
        type=Path,
        help="Passing strict_entry_gate_manifest.json for this exact sample.",
    )
    parser.add_argument("--raw-file", required=True, type=Path, help="Raw file used to create the Agent entry state.")
    parser.add_argument("--mdmsp", required=True, type=Path)
    parser.add_argument("--targets", type=Path, help="Optional high-recall target CSV passed into feature-first screening.")
    parser.add_argument("--manual-targets", type=Path, help="Manual/senior/screenshot target CSV. When supplied, target back-search and false-negative audit are mandatory.")
    parser.add_argument("--raw-feature-universe", type=Path, help="Raw feature/MS2 universe CSV used for mandatory manual target back-search.")
    parser.add_argument("--feature-table", type=Path, help="Accepted chromatographic feature table. If omitted, pyOpenMS detects MS1 features from --mzml.")
    parser.add_argument("--feature-ms2-link-audit", type=Path, help="Existing feature_mgf_ms2_link_audit.csv. If omitted, --mgf is used to build it from fresh candidates.")
    parser.add_argument("--mgf", type=Path, help="MGF/MS2 file used to auto-build feature-MS2 linkage when --feature-ms2-link-audit is absent.")
    parser.add_argument("--mzml", type=Path, help="mzML file used to auto-build targeted EIC peak evidence when --peak-evidence is absent.")
    parser.add_argument("--polarity", choices=["POS", "NEG"], required=True)
    parser.add_argument("--library-matches", type=Path)
    parser.add_argument("--public-msms-libraries", nargs="+", type=Path, help="Local MassBank/GNPS/MoNA-style MGF libraries matched after peak-MS2 linkage.")
    parser.add_argument("--sirius-formulas", type=Path)
    parser.add_argument("--literature-target-audit", type=Path)
    parser.add_argument("--peak-evidence", type=Path)
    parser.add_argument("--targeted-peak-evidence", type=Path)
    parser.add_argument("--peakview-review", type=Path, help="Filled PeakView/manual review CSV; converted into feature_peak_evidence_audit.csv.")
    parser.add_argument("--feature-cross-validation", type=Path)
    parser.add_argument("--standards", type=Path)
    parser.add_argument("--rt-library", type=Path)
    parser.add_argument("--dad-pda", type=Path)
    parser.add_argument("--target-classes", default="all", help="User-selected classes for review prioritization only.")
    parser.add_argument("--blank-qc-summary", type=Path)
    parser.add_argument("--vendor-status", type=Path)
    parser.add_argument("--vendor-manifest", type=Path)
    parser.add_argument("--tools-dir", type=Path)
    parser.add_argument("--mzmine-batch-template", type=Path, help="Validated MZmine batch template with {{TOKENS}} for formal MZmine batch preparation.")
    parser.add_argument("--mzmine-batch-profile-template", type=Path, help="Optional feature extraction parameter profile CSV.")
    parser.add_argument("--mzmine-app-dir", type=Path, help="Optional MZmine app directory for retry controller.")
    parser.add_argument("--pubchem-cache-db", type=Path, help="Local PubChem SQLite cache. Defaults to analysis_dir/pubchem_local_cache.sqlite.")
    parser.add_argument("--pubchem-online", action="store_true", help="Allow PubChem PUG-REST requests for missing cache entries.")
    parser.add_argument("--pubchem-include-ms", action="store_true", help="Cache PubChem Mass Spectrometry section summaries.")
    parser.add_argument("--pubchem-max-rows", type=int, default=0, help="Limit online/local PubChem cache rows for bounded foreground runs; 0 means all rows.")
    parser.add_argument("--literature-online", action="store_true", help="Search CrossRef for bounded named candidates after peak and identity evidence exist.")
    parser.add_argument("--literature-max-candidates", type=int, default=50)
    parser.add_argument(
        "--literature-corpus",
        type=Path,
        default=RESOURCES / "literature_corpus_v2" / "plant_lcms_literature_corpus.csv",
        help="DOI/title metadata catalog used to display traceable literature sources.",
    )
    parser.add_argument(
        "--literature-ms-evidence",
        type=Path,
        default=RESOURCES / "literature_ms_evidence_v4" / "literature_ms_evidence.csv",
        help="Structured precursor/polarity/fragment literature evidence rows.",
    )
    parser.add_argument(
        "--private-literature-ms-evidence",
        nargs="+",
        type=Path,
        help="Local-only institutionally accessed literature MS evidence; never bundled or redistributed.",
    )
    parser.add_argument("--java", type=Path, help="Optional Java executable for MZmine retry controller.")
    parser.add_argument("--javac", type=Path, help="Optional javac executable for MZmine retry controller.")
    parser.add_argument("--sirius-exe", type=Path, help="Optional SIRIUS executable for bounded pre-identity evidence generation.")
    parser.add_argument(
        "--sirius-max-spectra",
        type=int,
        default=80,
        help="Maximum richest linked-feature spectra for the in-pipeline SIRIUS route; 0 means all eligible spectra.",
    )
    parser.add_argument("--sirius-timeout-minutes", type=int, default=120)
    parser.add_argument("--peakview-required", action="store_true", help="Block final reporting unless candidate-level PeakView/vendor XIC/manual evidence is present.")
    parser.add_argument(
        "--postflight-peakview-max-candidates",
        type=int,
        default=200,
        help="Bound the postflight PeakView/SCIEX route probe; 0 means all candidates.",
    )
    parser.add_argument(
        "--postflight-run-sciex-converter-probe",
        action="store_true",
        help="Run the slow SCIEX raw-conversion probe during postflight. Default skips it because it is not candidate-level XIC evidence.",
    )
    parser.add_argument("--skip-postflight-audits", action="store_true", help="Debug only. Do not skip for real analyses.")
    parser.add_argument("--postflight-tool-retries", action="store_true", help="Opt in to slow SIRIUS/MZmine diagnostic retry sweeps after analysis. Scientific postflight gates still run by default.")
    parser.add_argument(
        "--stop-after",
        choices=["identity_evidence"],
        help="Write a resumable review checkpoint after identity/reference evidence and before scientific promotion gates.",
    )
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.20)
    parser.add_argument("--fragment-tolerance-da", type=float, default=0.06)
    parser.add_argument(
        "--literature-ms1-match-mode",
        choices=["ppm", "decimal_places", "leading_three"],
        default="ppm",
    )
    parser.add_argument("--literature-ms1-match-value", default="10")
    parser.add_argument(
        "--literature-ms2-match-mode",
        choices=["da", "decimal_places", "leading_three"],
        default="da",
    )
    parser.add_argument("--literature-ms2-match-value", default="0.06")
    parser.add_argument("--neutral-loss-tolerance-da", type=float, default=0.25)
    parser.add_argument("--min-ms2-peaks", type=int, default=3)
    parser.add_argument("--openms-noise-threshold-int", type=float, help="Optional explicit OpenMS MS1 noise threshold; otherwise sampled percentile estimation is recorded.")
    parser.add_argument("--disable-openms-feature-detection", action="store_true", help="Legacy/debug only: use the MGF rule-screening fallback instead of MS1 feature detection.")
    args = parser.parse_args()

    def validate_literature_match_value(mode: str, raw_value: str, label: str) -> float:
        try:
            value = float(raw_value)
        except ValueError as exc:
            raise SystemExit(f"{label}_must_be_numeric") from exc
        if not math.isfinite(value):
            raise SystemExit(f"{label}_must_be_finite")
        if mode == "leading_three" and value != 3:
            raise SystemExit(f"{label}_must_be_3_for_leading_three")
        if mode == "decimal_places" and (not value.is_integer() or not 0 <= value <= 6):
            raise SystemExit(f"{label}_must_be_integer_0_to_6_for_decimal_places")
        if mode in {"ppm", "da"} and value <= 0:
            raise SystemExit(f"{label}_must_be_positive")
        return value

    literature_ms1_match_value = validate_literature_match_value(
        args.literature_ms1_match_mode,
        args.literature_ms1_match_value,
        "literature_ms1_match_value",
    )
    literature_ms2_match_value = validate_literature_match_value(
        args.literature_ms2_match_mode,
        args.literature_ms2_match_value,
        "literature_ms2_match_value",
    )

    agent_state = validate_agent_state(args.agent_state, args.entry_gate_manifest)
    entry_gate_manifest = validate_entry_gate_manifest(args.entry_gate_manifest, args.polarity, args.raw_file)
    analysis_route_path = resolve_analysis_route_path(args.analysis_dir, args.entry_gate_manifest)
    require_file(args.mdmsp, "mdmsp")
    require_file(args.literature_ms_evidence, "literature_ms_evidence")
    for index, private_literature_path in enumerate(args.private_literature_ms_evidence or [], start=1):
        require_file(private_literature_path, f"private_literature_ms_evidence_{index}")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    steps: list[dict[str, Any]] = []
    auto_manual_targets: list[Path] = []
    if not args.manual_targets:
        auto_manual_targets = discover_manual_target_inputs(args.analysis_dir, args.out_dir)
        if auto_manual_targets:
            args.manual_targets = merge_discovered_manual_targets(auto_manual_targets, args.out_dir)
    if (args.manual_targets or args.targets) and not args.raw_feature_universe:
        if not args.mgf:
            raise SystemExit("blocked_missing_mgf_for_auto_raw_feature_universe")
        require_file(args.mgf, "mgf_for_auto_raw_feature_universe")
        raw_universe_dir = args.out_dir / "00_auto_raw_feature_universe"
        auto_universe_source = "manual_or_route_target_backsearch"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "discover_from_mgf.py"),
                    "--mgf",
                    str(args.mgf),
                    "--out-dir",
                    str(raw_universe_dir),
                    "--source-file",
                    str(args.raw_file),
                    "--sample-group",
                    f"{entry_gate_manifest.get('plant', 'sample')}_{entry_gate_manifest.get('plant_part', 'part')}_{args.polarity}",
                    "--ppm",
                    str(args.ppm),
                    "--fragment-tol",
                    str(args.fragment_tolerance_da),
                    "--mz-abs-tol",
                    "0.005",
                    "--ion-mode",
                    args.polarity,
                    "--ion-mode-source",
                    f"final_pipeline_auto_{auto_universe_source}",
                ],
                raw_universe_dir,
                "00_auto_raw_feature_universe_from_mgf",
            )
        )
        args.raw_feature_universe = raw_universe_dir / "mgf_all_features.csv"
        require_file(args.raw_feature_universe, "auto_raw_feature_universe")
    if args.targets:
        require_file(args.targets, "targets")
    if args.manual_targets:
        require_file(args.manual_targets, "manual_targets")
        if not args.raw_feature_universe:
            raise SystemExit("blocked_missing_raw_feature_universe_for_manual_target_backsearch")
        require_file(args.raw_feature_universe, "raw_feature_universe")
    if args.feature_ms2_link_audit:
        require_file(args.feature_ms2_link_audit, "feature_ms2_link_audit")
    if args.feature_table:
        require_file(args.feature_table, "feature_table")
    if args.mgf:
        require_file(args.mgf, "mgf")
    if args.mzml:
        require_file(args.mzml, "mzml")
        mzmine_batch_dir = args.out_dir / "00b_mzmine_formal_batch"
        mzmine_batch_cmd = [
            sys.executable,
            str(SCRIPTS / "prepare_mzmine_formal_batch.py"),
            "--mzml",
            str(args.mzml),
            "--out-dir",
            str(mzmine_batch_dir),
            "--route",
            str(analysis_route_path),
            "--polarity",
            args.polarity,
        ]
        if args.mzmine_batch_template:
            mzmine_batch_cmd.extend(["--batch-template", str(args.mzmine_batch_template)])
        if args.mzmine_batch_profile_template:
            mzmine_batch_cmd.extend(["--profile-template", str(args.mzmine_batch_profile_template)])
        if args.mzmine_app_dir:
            mzmine_console = args.mzmine_app_dir / "bin" / "mzmine_console.exe"
            if mzmine_console.exists():
                mzmine_batch_cmd.extend(["--mzmine-console", str(mzmine_console)])
        steps.append(run_step(mzmine_batch_cmd, mzmine_batch_dir, "00b_mzmine_formal_batch_preparation"))
    if args.peakview_review:
        require_file(args.peakview_review, "peakview_review")
    effective_targets = args.targets
    effective_library_matches = args.library_matches
    effective_sirius_formulas = args.sirius_formulas
    effective_feature_ms2_link_audit = args.feature_ms2_link_audit
    effective_peak_evidence = args.peak_evidence
    effective_targeted_peak_evidence = args.targeted_peak_evidence
    effective_eic_summary: Path | None = None
    independent_target_backsearch_csv: Path | None = None
    manual_backsearch_csv: Path | None = None
    merged_target_audit_csv: Path | None = None
    targeted_eic_rescue_audit: Path | None = None
    targeted_eic_rescue_accepted: Path | None = None
    openms_feature_manifest: Path | None = None
    openms_feature_xml: Path | None = None
    sirius_route_manifest: Path | None = None
    sirius_feature_evidence_summary: Path | None = None

    if args.manual_targets:
        manual_dir = args.out_dir / "00_manual_target_backsearch"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "target_backsearch_raw_features.py"),
                    "--targets",
                    str(args.manual_targets),
                    "--features",
                    str(args.raw_feature_universe),
                    "--out-dir",
                    str(manual_dir),
                    "--ppm",
                    str(args.ppm),
                    "--mz-abs-tolerance",
                    "0.005",
                    "--rt-tolerance-min",
                    "0.25",
                    "--fragment-tolerance",
                    "0.05",
                    "--top-candidates",
                    "8",
                ],
                manual_dir,
                "00_manual_target_backsearch",
            )
        )
        manual_backsearch_csv = manual_dir / "target_backsearch_audit.csv"
        require_file(manual_backsearch_csv, "manual_target_backsearch_audit")
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "score_target_coverage.py"),
                    "--audit",
                    str(manual_backsearch_csv),
                    "--out-dir",
                    str(args.out_dir / "00_manual_target_coverage_score"),
                    "--max-ppm",
                    str(args.ppm),
                ],
                args.out_dir / "00_manual_target_coverage_score",
                "00_manual_target_coverage_score",
            )
        )
        union_paths = [args.manual_targets]
        union_labels = ["manual_targets"]
        if args.targets:
            union_paths.insert(0, args.targets)
            union_labels.insert(0, "route_or_literature_targets")
        effective_targets = merge_csv_rows(
            union_paths,
            args.out_dir / "00_high_recall_target_union" / "high_recall_targets_with_manual_union.csv",
            union_labels,
        )
        target_audit_paths = [manual_backsearch_csv]
        target_audit_labels = ["manual_target_backsearch"]
        if args.literature_target_audit and args.literature_target_audit.exists():
            target_audit_paths.insert(0, args.literature_target_audit)
            target_audit_labels.insert(0, "route_or_literature_target_backsearch")
        merged_target_audit_csv = merge_csv_rows(
            target_audit_paths,
            args.out_dir / "00_merged_target_backsearch_audit" / "target_backsearch_audit_merged.csv",
            target_audit_labels,
        )

    if effective_targets and args.raw_feature_universe:
        independent_dir = args.out_dir / "00_independent_full_raw_target_rescue"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "target_backsearch_raw_features.py"),
                    "--targets",
                    str(effective_targets),
                    "--features",
                    str(args.raw_feature_universe),
                    "--out-dir",
                    str(independent_dir),
                    "--ppm",
                    str(args.ppm),
                    "--mz-abs-tolerance",
                    "0.005",
                    "--rt-tolerance-min",
                    "0.25",
                    "--fragment-tolerance",
                    "0.05",
                    "--top-candidates",
                    "8",
                ],
                independent_dir,
                "00_independent_full_raw_target_rescue",
            )
        )
        independent_target_backsearch_csv = independent_dir / "target_backsearch_audit.csv"
        require_file(independent_target_backsearch_csv, "independent_full_raw_target_rescue")

    feature_dir = args.out_dir / "01_feature_first_fresh_screening"
    peak_first_route = not args.disable_openms_feature_detection
    accepted_feature_table = args.feature_table
    if effective_feature_ms2_link_audit is None and peak_first_route:
        if accepted_feature_table is None:
            if not args.mzml:
                raise SystemExit("blocked_missing_mzml_for_openms_feature_detection")
            openms_dir = args.out_dir / "01_openms_feature_detection"
            openms_command = [
                sys.executable,
                str(SCRIPTS / "extract_openms_feature_table.py"),
                "--mzml",
                str(args.mzml),
                "--out-dir",
                str(openms_dir),
            ]
            if args.openms_noise_threshold_int is not None:
                openms_command.extend(["--noise-threshold-int", str(args.openms_noise_threshold_int)])
            steps.append(run_step(openms_command, openms_dir, "01_openms_feature_detection"))
            accepted_feature_table = openms_dir / "openms_features_standard.csv"
            openms_feature_manifest = openms_dir / "openms_feature_detection_manifest.json"
            openms_feature_xml = openms_dir / "openms_features.featureXML"
            require_file(accepted_feature_table, "openms_feature_table")
            require_file(openms_feature_manifest, "openms_feature_detection_manifest")
            require_file(openms_feature_xml, "openms_feature_xml")
        if not args.mgf:
            raise SystemExit("blocked_missing_mgf_for_feature_ms2_linkage")
        link_dir = args.out_dir / "01a_feature_mgf_ms2_link_audit"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "link_feature_table_to_mgf.py"),
                    "--feature-table",
                    str(accepted_feature_table),
                    "--mgf",
                    str(args.mgf),
                    "--out-dir",
                    str(link_dir),
                    "--ppm-tolerance",
                    str(args.ppm),
                    "--mz-abs-tolerance",
                    "0.01",
                    "--rt-tolerance-min",
                    str(args.rt_tolerance_min),
                    "--min-fragments",
                    str(args.min_ms2_peaks),
                ],
                link_dir,
                "01a_feature_mgf_ms2_link_audit",
            )
        )
        effective_feature_ms2_link_audit = link_dir / "feature_mgf_ms2_link_audit.csv"
        require_file(effective_feature_ms2_link_audit, "feature_ms2_link_audit")

    if peak_first_route:
        if effective_feature_ms2_link_audit is None:
            raise SystemExit("blocked_missing_peak_first_feature_ms2_link_audit")
        candidate_command = [
            sys.executable,
            str(SCRIPTS / "build_peak_first_candidate_universe.py"),
            "--feature-ms2-link-audit",
            str(effective_feature_ms2_link_audit),
            "--out-dir",
            str(feature_dir),
            "--ppm",
            str(args.ppm),
            "--fragment-tolerance-da",
            str(args.fragment_tolerance_da),
            "--min-ms2-peaks",
            str(args.min_ms2_peaks),
            "--polarity",
            args.polarity,
        ]
        if effective_targets:
            candidate_command.extend(["--targets", str(effective_targets)])
        steps.append(run_step(candidate_command, feature_dir, "01_peak_first_candidate_universe"))
    else:
        feature_command = [
            sys.executable,
            str(SCRIPTS / "build_feature_first_fresh_screening.py"),
            "--mdmsp",
            str(args.mdmsp),
            "--out-dir",
            str(feature_dir),
            "--ppm",
            str(args.ppm),
            "--fragment-tolerance-da",
            str(args.fragment_tolerance_da),
            "--neutral-loss-tolerance-da",
            str(args.neutral_loss_tolerance_da),
            "--min-ms2-peaks",
            str(args.min_ms2_peaks),
        ]
        if effective_targets:
            feature_command.extend(["--targets", str(effective_targets)])
        steps.append(run_step(feature_command, feature_dir, "01_feature_first_fresh_screening_legacy_fallback"))
        if effective_feature_ms2_link_audit is None:
            if not args.mgf:
                raise SystemExit("blocked_missing_feature_ms2_link_audit_or_mgf")
            legacy_feature_csv = feature_dir / "feature_first_fresh_initial_screening_candidates.csv"
            link_dir = args.out_dir / "01a_feature_mgf_ms2_link_audit"
            steps.append(
                run_step(
                    [
                        sys.executable,
                        str(SCRIPTS / "link_feature_table_to_mgf.py"),
                        "--feature-table",
                        str(legacy_feature_csv),
                        "--mgf",
                        str(args.mgf),
                        "--out-dir",
                        str(link_dir),
                        "--ppm-tolerance",
                        str(args.ppm),
                        "--mz-abs-tolerance",
                        "0.01",
                        "--rt-tolerance-min",
                        str(args.rt_tolerance_min),
                        "--min-fragments",
                        str(args.min_ms2_peaks),
                    ],
                    link_dir,
                    "01a_feature_mgf_ms2_link_audit_legacy_fallback",
                )
            )
            effective_feature_ms2_link_audit = link_dir / "feature_mgf_ms2_link_audit.csv"
            require_file(effective_feature_ms2_link_audit, "feature_ms2_link_audit")

    feature_summary = read_json(feature_dir / "feature_first_fresh_initial_screening_summary.json")
    if feature_summary.get("old_candidate_table_used_as_input") is not False:
        raise SystemExit("blocked_reverse_fitted_or_candidate_first_screening")
    feature_csv = feature_dir / "feature_first_fresh_initial_screening_candidates.csv"
    require_file(feature_csv, "feature_first_candidates")

    acquisition_gap_dir = args.out_dir / "01a1_ms2_acquisition_gap"
    acquisition_feature_table = accepted_feature_table or feature_csv
    acquisition_gap_cmd = [
        sys.executable,
        str(SCRIPTS / "build_ms2_acquisition_gap_list.py"),
        "--feature-table",
        str(acquisition_feature_table),
        "--feature-ms2-link-audit",
        str(effective_feature_ms2_link_audit),
        "--out-dir",
        str(acquisition_gap_dir),
        "--polarity",
        args.polarity,
        "--top-n",
        "500",
    ]
    steps.append(run_step(acquisition_gap_cmd, acquisition_gap_dir, "01a1_ms2_acquisition_gap"))
    acquisition_gap_csv = acquisition_gap_dir / "ms2_acquisition_gap_list.csv"
    acquisition_top_csv = acquisition_gap_dir / "ms2_targeted_acquisition_top.csv"
    acquisition_gap_summary_json = acquisition_gap_dir / "ms2_acquisition_gap_summary.json"
    require_file(acquisition_gap_csv, "ms2_acquisition_gap_list")
    require_file(acquisition_top_csv, "ms2_targeted_acquisition_top")
    require_file(acquisition_gap_summary_json, "ms2_acquisition_gap_summary")
    acquisition_gap_summary = read_json(acquisition_gap_summary_json)

    public_library_manifest: Path | None = None
    if args.public_msms_libraries:
        for library_path in args.public_msms_libraries:
            require_file(library_path, "public_msms_library")
        public_library_dir = args.out_dir / "01e_public_msms_library_matching"
        library_command = [
            sys.executable,
            str(SCRIPTS / "match_public_mgf_library.py"),
            "--features",
            str(feature_csv),
            "--libraries",
            *[str(path) for path in args.public_msms_libraries],
            "--out-dir",
            str(public_library_dir),
            "--precursor-ppm",
            str(args.ppm),
            "--min-cosine",
            "0.60",
            "--min-shared",
            "3",
        ]
        steps.append(run_step(library_command, public_library_dir, "01e_public_msms_library_matching"))
        effective_library_matches = public_library_dir / "public_library_feature_matches.csv"
        public_library_manifest = public_library_dir / "public_library_match_manifest.json"
        require_file(effective_library_matches, "public_library_feature_matches")
        require_file(public_library_manifest, "public_library_match_manifest")
    else:
        public_library_dir = args.out_dir / "01e_public_msms_library_matching"
        public_library_dir.mkdir(parents=True, exist_ok=True)
        public_library_manifest = public_library_dir / "public_library_match_manifest.json"
        public_library_manifest.write_text(
            json.dumps(
                {
                    "status": "blocked_missing_input",
                    "blocking_reason": "No local MassBank/GNPS/MoNA-style MGF library was configured.",
                    "main_promotion_satisfied": False,
                },
                ensure_ascii=True,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    if effective_peak_evidence is None and args.peakview_review:
        peakview_dir = args.out_dir / "01c_peakview_manual_review_evidence"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "audit_feature_peak_evidence.py"),
                    "--feature-table",
                    str(args.peakview_review),
                    "--out-dir",
                    str(peakview_dir),
                    "--ms2-rt-tolerance-min",
                    str(args.rt_tolerance_min),
                ],
                peakview_dir,
                "01c_peakview_manual_review_evidence",
            )
        )
        effective_peak_evidence = peakview_dir / "feature_peak_evidence_audit.csv"
        require_file(effective_peak_evidence, "peakview_manual_peak_evidence")

    if effective_peak_evidence is None and peak_first_route:
        peak_table_dir = args.out_dir / "01c_openms_feature_peak_evidence"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "audit_feature_peak_evidence.py"),
                    "--feature-table",
                    str(feature_csv),
                    "--out-dir",
                    str(peak_table_dir),
                    "--ms2-rt-tolerance-min",
                    str(args.rt_tolerance_min),
                    "--max-peak-width-min",
                    "1.50",
                ],
                peak_table_dir,
                "01c_openms_feature_peak_evidence",
            )
        )
        effective_peak_evidence = peak_table_dir / "feature_peak_evidence_audit.csv"
        require_file(effective_peak_evidence, "openms_feature_peak_evidence")

    # mzML EIC metrics must be merged before identity scoring. OpenMS feature
    # evidence is useful input, but it is not a substitute for current-run EIC.
    if args.mzml and peak_first_route and args.peak_evidence is None and args.peakview_review is None:
        eic_dir = args.out_dir / "01c_targeted_eic_peak_evidence"
        feature_count = len(read_csv(feature_csv))
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "extract_eic_peak_images.py"),
                    "--mzml",
                    str(args.mzml),
                    "--features",
                    str(feature_csv),
                    "--out-dir",
                    str(eic_dir / "eic_images_and_audit"),
                    "--ppm-tolerance",
                    str(args.ppm),
                    "--mz-abs-tolerance",
                    "0.01",
                    "--rt-window-min",
                    "1.0",
                    "--local-rt-window-min",
                    "0.15",
                    "--apex-tolerance-min",
                    str(args.rt_tolerance_min),
                    "--max-peak-width-min",
                    "1.50",
                    "--max-features",
                    str(max(feature_count, 1)),
                    "--max-images",
                    "200",
                ],
                eic_dir / "eic_images_and_audit",
                "01c_extract_targeted_eic_peak_images",
            )
        )
        eic_audit = eic_dir / "eic_images_and_audit" / "eic_peak_image_audit.csv"
        effective_eic_summary = eic_dir / "eic_images_and_audit" / "eic_peak_image_summary.json"
        require_file(eic_audit, "eic_peak_image_audit")
        require_file(effective_eic_summary, "eic_peak_image_summary")
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "audit_feature_peak_evidence.py"),
                    "--feature-table",
                    str(feature_csv),
                    "--eic-audit",
                    str(eic_audit),
                    "--out-dir",
                    str(eic_dir / "merged_feature_peak_evidence"),
                    "--ms2-rt-tolerance-min",
                    str(args.rt_tolerance_min),
                    "--max-peak-width-min",
                    "1.50",
                ],
                eic_dir / "merged_feature_peak_evidence",
                "01c_merge_eic_feature_peak_evidence",
            )
        )
        effective_peak_evidence = eic_dir / "merged_feature_peak_evidence" / "feature_peak_evidence_audit.csv"
        effective_targeted_peak_evidence = effective_peak_evidence
        require_file(effective_peak_evidence, "targeted_eic_peak_evidence")

    # OpenMS can miss low-S/N, broad, or one-point target traces. Rescue only
    # targets absent from the peak-first pool and keep them review-only.
    if effective_targets and independent_target_backsearch_csv and args.mzml:
        rescue_dir = args.out_dir / "01d_targeted_eic_feature_miss_rescue"
        prepare_dir = rescue_dir / "prepare"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "build_targeted_eic_rescue.py"),
                    "--mode",
                    "prepare",
                    "--targets",
                    str(effective_targets),
                    "--candidates",
                    str(feature_csv),
                    "--out-dir",
                    str(prepare_dir),
                    "--ppm",
                    str(args.ppm),
                    "--rt-tolerance-min",
                    "0.25",
                ],
                prepare_dir,
                "01d_prepare_targeted_eic_feature_miss_rescue",
            )
        )
        rescue_input = prepare_dir / "targeted_eic_rescue_input.csv"
        require_file(rescue_input, "targeted_eic_rescue_input")
        rescue_input_rows = read_csv(rescue_input)
        if rescue_input_rows:
            eic_rescue_dir = rescue_dir / "eic"
            steps.append(
                run_step(
                    [
                        sys.executable,
                        str(SCRIPTS / "extract_eic_peak_images.py"),
                        "--mzml",
                        str(args.mzml),
                        "--features",
                        str(rescue_input),
                        "--out-dir",
                        str(eic_rescue_dir),
                        "--ppm-tolerance",
                        str(args.ppm),
                        "--mz-abs-tolerance",
                        "0.01",
                        "--rt-window-min",
                        "1.0",
                        "--local-rt-window-min",
                        "0.15",
                        "--apex-tolerance-min",
                        str(args.rt_tolerance_min),
                        "--max-peak-width-min",
                        "1.50",
                        "--max-features",
                        str(len(rescue_input_rows)),
                    ],
                    eic_rescue_dir,
                    "01d_extract_targeted_eic_feature_miss_rescue",
                )
            )
            rescue_audit_dir = rescue_dir / "audit"
            steps.append(
                run_step(
                    [
                        sys.executable,
                        str(SCRIPTS / "build_targeted_eic_rescue.py"),
                        "--mode",
                        "audit",
                        "--rescue-input",
                        str(rescue_input),
                        "--eic-audit",
                        str(eic_rescue_dir / "eic_peak_image_audit.csv"),
                        "--backsearch-audit",
                        str(independent_target_backsearch_csv),
                        "--out-dir",
                        str(rescue_audit_dir),
                        "--min-ms2-peaks",
                        str(args.min_ms2_peaks),
                    ],
                    rescue_audit_dir,
                    "01d_audit_targeted_eic_feature_miss_rescue",
                )
            )
            targeted_eic_rescue_audit = rescue_audit_dir / "targeted_eic_rescue_audit.csv"
            targeted_eic_rescue_accepted = rescue_audit_dir / "targeted_eic_rescue_accepted.csv"
            require_file(targeted_eic_rescue_audit, "targeted_eic_rescue_audit")
            require_file(targeted_eic_rescue_accepted, "targeted_eic_rescue_accepted")

    candidate_mgf: Path | None = None
    candidate_mgf_summary: Path | None = None
    candidate_mgf_source = args.raw_feature_universe or (feature_csv if args.sirius_exe and not args.sirius_formulas else None)
    if candidate_mgf_source:
        candidate_mgf_dir = args.out_dir / "01b_candidate_mgf_from_features"
        ion_type = "[M+H]+" if args.polarity == "POS" else "[M-H]-"
        steps.append(
            run_step(
                [
                    sys.executable,
                    str(SCRIPTS / "build_candidate_mgf_from_features.py"),
                    "--features",
                    str(candidate_mgf_source),
                    "--candidates",
                    str(feature_csv),
                    "--out-mgf",
                    str(candidate_mgf_dir / "candidate_feature_spectra.mgf"),
                    "--out-summary",
                    str(candidate_mgf_dir / "candidate_feature_spectra_summary.json"),
                    "--ion-type",
                    ion_type,
                ],
                candidate_mgf_dir,
                "01b_candidate_mgf_from_features",
            )
        )
        candidate_mgf = candidate_mgf_dir / "candidate_feature_spectra.mgf"
        candidate_mgf_summary = candidate_mgf_dir / "candidate_feature_spectra_summary.json"
        require_file(candidate_mgf, "candidate_feature_spectra_mgf")
        require_file(candidate_mgf_summary, "candidate_feature_spectra_summary")

    sirius_route_dir = args.out_dir / "01f_sirius_identity_evidence"
    sirius_route_dir.mkdir(parents=True, exist_ok=True)
    sirius_route_manifest = sirius_route_dir / "sirius_route_manifest.json"
    sirius_route: dict[str, Any] = {
        "status": "not_used_optional",
        "reason": "SIRIUS executable and existing summary were not supplied.",
        "configured_executable": str(args.sirius_exe or ""),
        "input_summary": str(args.sirius_formulas or ""),
        "candidate_mgf": str(candidate_mgf or ""),
        "max_spectra": args.sirius_max_spectra,
    }
    raw_sirius_summary_dir: Path | None = None
    if args.sirius_formulas:
        require_file(args.sirius_formulas, "sirius_formulas")
        supplied_headers = set(csv_header(args.sirius_formulas))
        if {"feature_id", "sirius_evidence_status", "sirius_formula"}.issubset(supplied_headers):
            effective_sirius_formulas = args.sirius_formulas
            sirius_route.update(
                {
                    "status": "complete",
                    "reason": "A normalized current-feature SIRIUS evidence table was supplied.",
                    "feature_evidence": str(effective_sirius_formulas),
                }
            )
        else:
            raw_sirius_summary_dir = args.sirius_formulas.parent
    elif args.sirius_exe:
        if not args.sirius_exe.is_file():
            effective_sirius_formulas = None
            sirius_route.update(
                {
                    "status": "blocked_missing_artifact",
                    "reason": f"Configured SIRIUS executable does not exist: {args.sirius_exe}",
                }
            )
        elif candidate_mgf is None:
            effective_sirius_formulas = None
            sirius_route.update(
                {
                    "status": "blocked_missing_input",
                    "reason": "No linked-feature MGF was available for SIRIUS.",
                }
            )
        else:
            sirius_summary_dir = sirius_route_dir / "raw_summary"
            sirius_project = sirius_route_dir / "project.sirius"
            sirius_cmd = [
                sys.executable,
                str(SCRIPTS / "run_sirius_validation.py"),
                "--sirius-exe",
                str(args.sirius_exe),
                "--mgf",
                str(candidate_mgf),
                "--project",
                str(sirius_project),
                "--summary-dir",
                str(sirius_summary_dir),
                "--max-spectra",
                str(args.sirius_max_spectra),
                "--min-peaks",
                str(max(args.min_ms2_peaks, 4)),
                "--ppm",
                str(args.ppm),
                "--ion-type",
                "[M+H]+" if args.polarity == "POS" else "[M-H]-",
                "--timeout-minutes",
                str(args.sirius_timeout_minutes),
                "--cores",
                "2",
                "--buffer",
                "2",
            ]
            sirius_run = run_postflight(sirius_cmd, sirius_route_dir / "run_sirius_identity_evidence.log")
            sirius_status_path = sirius_summary_dir / "sirius_validation_status.json"
            sirius_status = read_json(sirius_status_path) if sirius_status_path.is_file() else {}
            run_section = sirius_status.get("run", {}) if isinstance(sirius_status, dict) else {}
            failure_text = json.dumps(sirius_status, ensure_ascii=True).lower()
            if sirius_run["returncode"] == 0:
                raw_sirius_summary_dir = sirius_summary_dir
                sirius_route.update(
                    {
                        "status": "raw_output_available_pending_feature_mapping",
                        "reason": "SIRIUS summary CSVs were written and require current-feature mapping.",
                        "run": sirius_run,
                        "validation_status": str(sirius_status_path),
                    }
                )
            else:
                effective_sirius_formulas = None
                blocked_login = any(
                    marker in failure_text
                    for marker in ("not logged in", "no valid refresh token", "license", "terms", "blocked_preflight")
                )
                sirius_route.update(
                    {
                        "status": "blocked_method_or_license" if blocked_login else "blocked_missing_artifact",
                        "reason": str(run_section.get("reason") or "SIRIUS did not write usable summary CSVs."),
                        "run": sirius_run,
                        "validation_status": str(sirius_status_path),
                    }
                )

    if raw_sirius_summary_dir:
        sirius_merge_dir = sirius_route_dir / "current_feature_evidence"
        sirius_merge_cmd = [
            sys.executable,
            str(SCRIPTS / "merge_sirius_feature_evidence.py"),
            "--feature-table",
            str(feature_csv),
            "--summary-dir",
            str(raw_sirius_summary_dir),
            "--out-dir",
            str(sirius_merge_dir),
            "--ppm",
            str(args.ppm),
            "--abs-da",
            "0.01",
            "--rt-tolerance-min",
            str(args.rt_tolerance_min),
        ]
        sirius_merge_run = run_postflight(sirius_merge_cmd, sirius_route_dir / "merge_sirius_feature_evidence.log")
        sirius_evidence_csv = sirius_merge_dir / "sirius_feature_evidence.csv"
        sirius_feature_evidence_summary = sirius_merge_dir / "sirius_feature_evidence_summary.json"
        sirius_merge_summary = (
            read_json(sirius_feature_evidence_summary) if sirius_feature_evidence_summary.is_file() else {}
        )
        if sirius_merge_run["returncode"] == 0 and read_csv(sirius_evidence_csv):
            effective_sirius_formulas = sirius_evidence_csv
            sirius_route.update(
                {
                    "status": "complete",
                    "reason": "SIRIUS output was strictly mapped to current feature IDs, precursor m/z, and RT.",
                    "feature_evidence": str(sirius_evidence_csv),
                    "feature_evidence_summary": str(sirius_feature_evidence_summary),
                    "mapping": sirius_merge_summary,
                }
            )
        else:
            effective_sirius_formulas = None
            sirius_route.update(
                {
                    "status": "blocked_missing_artifact",
                    "reason": "SIRIUS summaries did not produce any strict current-feature m/z and RT matches.",
                    "feature_evidence_summary": str(sirius_feature_evidence_summary),
                    "mapping": sirius_merge_summary,
                }
            )
    sirius_route_manifest.write_text(json.dumps(sirius_route, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    steps.append(
        {
            "step": "01f_sirius_identity_evidence",
            "status": sirius_route.get("status", "blocked_missing_artifact"),
            "expected_artifact": str(sirius_route_dir / "current_feature_evidence" / "sirius_feature_evidence.csv"),
            "actual_artifact": str(effective_sirius_formulas or ""),
            "route_manifest": str(sirius_route_manifest),
            "reason": sirius_route.get("reason", ""),
        }
    )

    same_peak_dir = args.out_dir / "02_candidate_to_feature_same_peak"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "audit_candidate_to_feature_same_peak.py"),
                "--candidates",
                str(feature_csv),
                "--feature-ms2-link-audit",
                str(effective_feature_ms2_link_audit),
                "--out-dir",
                str(same_peak_dir),
                "--ppm-tolerance",
                str(args.ppm),
                "--rt-tolerance-min",
                str(args.rt_tolerance_min),
                "--min-fragments",
                "4",
            ],
            same_peak_dir,
            "02_candidate_to_feature_same_peak",
        )
    )
    same_peak_csv = same_peak_dir / "candidate_to_feature_ms1_ms2_same_peak_audit.csv"
    require_file(same_peak_csv, "same_peak_audit")
    same_peak_summary = read_json(same_peak_dir / "candidate_to_feature_ms1_ms2_same_peak_summary.json")

    grouping_dir = args.out_dir / "03_isotope_adduct_grouping"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "group_isotopes_adducts.py"),
                "--features",
                str(feature_csv),
                "--out-dir",
                str(grouping_dir),
                "--polarity",
                args.polarity,
                "--ppm",
                str(args.ppm),
                "--abs-da",
                "0.01",
                "--rt-tolerance-min",
                "0.05",
            ],
            grouping_dir,
            "03_isotope_adduct_grouping",
        )
    )
    group_csv = grouping_dir / "isotope_adduct_feature_groups.csv"
    require_file(group_csv, "isotope_adduct_groups")
    group_summary = read_json(grouping_dir / "isotope_adduct_group_summary.json")

    refine_dir = args.out_dir / "04_strict_same_peak_refinement"
    refine_cmd = [
        sys.executable,
        str(SCRIPTS / "refine_strict_same_peak_candidates.py"),
        "--same-peak-audit",
        str(same_peak_csv),
        "--out-dir",
        str(refine_dir),
        "--ppm",
        str(args.ppm),
        "--rt-tolerance-min",
        "0.25",
        "--fragment-tolerance-da",
        str(args.fragment_tolerance_da),
    ]
    optional_pairs = [
        ("--library-matches", effective_library_matches),
        ("--sirius-formulas", effective_sirius_formulas),
        ("--literature-target-audit", merged_target_audit_csv or args.literature_target_audit),
        ("--peak-evidence", effective_peak_evidence),
        ("--targeted-peak-evidence", effective_targeted_peak_evidence),
    ]
    for flag, path in optional_pairs:
        if path and path.exists():
            refine_cmd.extend([flag, str(path)])
    steps.append(run_step(refine_cmd, refine_dir, "04_strict_same_peak_refinement"))
    refined_csv = refine_dir / "strict_same_peak_70_refined_manuscript_readiness.csv"
    require_file(refined_csv, "strict_same_peak_refined")
    refined_summary = read_json(refine_dir / "strict_same_peak_70_refined_summary.json")

    feature_rows = read_csv(feature_csv)
    peak_evidence_closure = build_peak_evidence_closure(
        candidate_count=len(feature_rows),
        peak_evidence=effective_peak_evidence,
        eic_summary=effective_eic_summary,
        peakview_review=args.peakview_review,
    )
    same_peak_rows = read_csv(same_peak_csv)
    group_rows = read_csv(group_csv)
    refined_rows = read_csv(refined_csv)
    master_rows = build_master_table(feature_rows, same_peak_rows, group_rows, refined_rows)
    if targeted_eic_rescue_accepted:
        master_rows = append_targeted_eic_rescue_rows(master_rows, read_csv(targeted_eic_rescue_accepted))
    if effective_targets and independent_target_backsearch_csv:
        master_rows = append_manual_target_recovery_rows(
            master_rows=master_rows,
            manual_targets=read_csv(effective_targets),
            target_backsearch_rows=read_csv(independent_target_backsearch_csv),
            ppm=args.ppm,
            rt_tolerance_min=0.25,
            feature_id_prefix="INDEPENDENT_TARGET_RESCUE",
            screening_label="independent_full_raw_target_rescue",
        )
    if args.manual_targets and manual_backsearch_csv:
        master_rows = append_manual_target_recovery_rows(
            master_rows=master_rows,
            manual_targets=read_csv(args.manual_targets),
            target_backsearch_rows=read_csv(manual_backsearch_csv),
            ppm=args.ppm,
            rt_tolerance_min=0.25,
            feature_id_prefix="MANUAL_RECOVERY",
            screening_label="manual_target_backsearch",
        )
    final_master_csv = args.out_dir / "final_master_evidence_table.csv"
    master_csv = final_master_csv
    write_csv(master_csv, master_rows)

    structure_branch_dir = args.out_dir / "04a_independent_rule_structure_branch"
    structure_branch_cmd = [
        sys.executable,
        str(SCRIPTS / "build_rule_structure_branch.py"),
        "--features",
        str(master_csv),
        "--out-dir",
        str(structure_branch_dir),
        "--polarity",
        args.polarity,
        "--fragment-tolerance-da",
        str(args.fragment_tolerance_da),
    ]
    steps.append(run_step(structure_branch_cmd, structure_branch_dir, "04a_independent_rule_structure_branch"))
    structure_branch_csv = structure_branch_dir / "independent_rule_structure_branch.csv"
    structure_branch_summary_json = structure_branch_dir / "independent_rule_structure_branch_summary.json"
    require_file(structure_branch_csv, "independent_rule_structure_branch")
    require_file(structure_branch_summary_json, "independent_rule_structure_branch_summary")

    identity_dir = args.out_dir / "04a_candidate_identity_assignment"
    identity_release_policy = SKILL_DIR / "resources" / "identity_release_policy_v1.json"
    require_file(identity_release_policy, "identity_release_policy")
    identity_cmd = [
        sys.executable,
        str(SCRIPTS / "build_candidate_identity_assignment.py"),
        "--master",
        str(master_csv),
        "--out-dir",
        str(identity_dir),
        "--polarity",
        args.polarity,
        "--identity-release-policy",
        str(identity_release_policy),
        "--ppm",
        str(args.ppm),
        "--fragment-tolerance-da",
        str(args.fragment_tolerance_da),
        "--structure-branch",
        str(structure_branch_csv),
    ]
    for flag, path in [
        ("--targets", effective_targets),
        ("--library-matches", effective_library_matches),
        ("--sirius-formulas", effective_sirius_formulas),
    ]:
        if path and path.exists():
            identity_cmd.extend([flag, str(path)])
    steps.append(run_step(identity_cmd, identity_dir, "04a_candidate_identity_assignment_initial"))
    identity_csv = identity_dir / "putative_identity_table.csv"
    identity_summary_json = identity_dir / "candidate_identity_summary.json"
    require_file(identity_csv, "candidate_identity_assignment")
    require_file(identity_summary_json, "candidate_identity_summary")

    pubchem_dir = args.out_dir / "04a0_pubchem_local_cache"
    pubchem_cache_db = args.pubchem_cache_db or (args.analysis_dir / "pubchem_local_cache.sqlite")
    pubchem_cmd = [
        sys.executable,
        str(SCRIPTS / "build_pubchem_local_cache.py"),
        "--input-table",
        str(identity_csv),
        "--cache-db",
        str(pubchem_cache_db),
        "--out-dir",
        str(pubchem_dir),
        "--name-column",
        "assigned_conservative_name",
    ]
    if args.pubchem_online:
        pubchem_cmd.append("--online")
    if args.pubchem_include_ms:
        pubchem_cmd.append("--include-ms")
    if args.pubchem_max_rows > 0:
        pubchem_cmd.extend(["--max-rows", str(args.pubchem_max_rows)])
    steps.append(run_step(pubchem_cmd, pubchem_dir, "04a0_pubchem_local_cache"))
    pubchem_hits_csv = pubchem_dir / "pubchem_local_cache_hits.csv"
    require_file(pubchem_hits_csv, "pubchem_local_cache_hits")

    identity_cmd_with_pubchem = list(identity_cmd) + ["--pubchem-candidates", str(pubchem_hits_csv)]
    steps.append(run_step(identity_cmd_with_pubchem, identity_dir, "04a_candidate_identity_assignment"))
    require_file(identity_csv, "candidate_identity_assignment")
    require_file(identity_summary_json, "candidate_identity_summary")
    literature_dir = args.out_dir / "04a1_candidate_literature_search"
    literature_cmd = [
        sys.executable,
        str(SCRIPTS / "search_candidate_literature.py"),
        "--candidates",
        str(identity_csv),
        "--route",
        str(analysis_route_path),
        "--out-dir",
        str(literature_dir),
        "--max-candidates",
        str(args.literature_max_candidates),
    ]
    if args.literature_online:
        literature_cmd.append("--online")
    steps.append(run_step(literature_cmd, literature_dir, "04a1_candidate_literature_search"))
    literature_matches_csv = literature_dir / "candidate_literature_matches.csv"
    literature_manifest = literature_dir / "candidate_literature_manifest.json"
    require_file(literature_matches_csv, "candidate_literature_matches")
    require_file(literature_manifest, "candidate_literature_manifest")

    effective_literature_ms_evidence = args.literature_ms_evidence
    literature_ms_union_csv: Path | None = None
    literature_ms_union_manifest: Path | None = None
    if args.private_literature_ms_evidence:
        literature_union_dir = args.out_dir / "04a1a_literature_ms_evidence_union"
        literature_union_cmd = [
            sys.executable,
            str(SCRIPTS / "build_literature_ms_evidence_union.py"),
            "--bundled",
            str(args.literature_ms_evidence),
            "--private",
            *[str(path) for path in args.private_literature_ms_evidence],
            "--out-dir",
            str(literature_union_dir),
        ]
        steps.append(run_step(literature_union_cmd, literature_union_dir, "04a1a_literature_ms_evidence_union"))
        literature_ms_union_csv = literature_union_dir / "literature_ms_evidence_union.csv"
        literature_ms_union_manifest = literature_union_dir / "literature_ms_evidence_union_manifest.json"
        require_file(literature_ms_union_csv, "literature_ms_evidence_union")
        require_file(literature_ms_union_manifest, "literature_ms_evidence_union_manifest")
        effective_literature_ms_evidence = literature_ms_union_csv

    literature_ms_dir = args.out_dir / "04a1b_feature_literature_ms_match"
    literature_ms_cmd = [
        sys.executable,
        str(SCRIPTS / "match_feature_literature_ms_evidence.py"),
        "--features",
        str(identity_csv),
        "--literature-evidence",
        str(effective_literature_ms_evidence),
        "--out-dir",
        str(literature_ms_dir),
        "--ms1-match-mode",
        args.literature_ms1_match_mode,
        "--ms2-match-mode",
        args.literature_ms2_match_mode,
        "--precursor-ppm",
        str(
            literature_ms1_match_value
            if args.literature_ms1_match_mode == "ppm"
            else args.ppm
        ),
        "--fragment-tolerance-da",
        str(
            literature_ms2_match_value
            if args.literature_ms2_match_mode == "da"
            else args.fragment_tolerance_da
        ),
        "--ms1-decimal-places",
        str(int(literature_ms1_match_value) if args.literature_ms1_match_mode == "decimal_places" else 3),
        "--ms2-decimal-places",
        str(int(literature_ms2_match_value) if args.literature_ms2_match_mode == "decimal_places" else 3),
    ]
    if args.literature_corpus and args.literature_corpus.exists():
        literature_ms_cmd.extend(["--literature-corpus", str(args.literature_corpus)])
    steps.append(run_step(literature_ms_cmd, literature_ms_dir, "04a1b_feature_literature_ms_match"))
    literature_ms_matches_csv = literature_ms_dir / "feature_literature_ms_matches.csv"
    literature_ms_summary = literature_ms_dir / "feature_literature_ms_match_summary.json"
    require_file(literature_ms_matches_csv, "feature_literature_ms_matches")
    require_file(literature_ms_summary, "feature_literature_ms_match_summary")

    reference_dir = args.out_dir / "04a2_substance_reference_evidence"
    reference_cmd = [
        sys.executable,
        str(SCRIPTS / "build_substance_reference_evidence.py"),
        "--identities",
        str(identity_csv),
        "--pubchem",
        str(pubchem_hits_csv),
        "--literature",
        str(literature_matches_csv),
        "--literature-ms-matches",
        str(literature_ms_matches_csv),
        "--out-dir",
        str(reference_dir),
    ]
    if effective_library_matches:
        reference_cmd.extend(["--library-matches", str(effective_library_matches)])
    steps.append(run_step(reference_cmd, reference_dir, "04a2_substance_reference_evidence"))
    substance_reference_csv = reference_dir / "substance_reference_evidence.csv"
    substance_reference_summary = reference_dir / "substance_reference_summary.json"
    require_file(substance_reference_csv, "substance_reference_evidence")
    require_file(substance_reference_summary, "substance_reference_summary")
    master_rows = read_csv(substance_reference_csv)
    write_csv(master_csv, master_rows)

    if args.stop_after == "identity_evidence":
        checkpoint_manifest = {
            "schema_version": 1,
            "status": "paused_review_identity_evidence",
            "stop_after": "identity_evidence",
            "analysis_dir": str(args.analysis_dir),
            "out_dir": str(args.out_dir),
            "candidate_rows": len(master_rows),
            "steps": steps,
            "outputs": {
                "accepted_chromatographic_feature_table": (
                    str(accepted_feature_table) if accepted_feature_table else ""
                ),
                "feature_ms2_link_audit": (
                    str(effective_feature_ms2_link_audit) if effective_feature_ms2_link_audit else ""
                ),
                "candidate_identity_assignment": str(identity_csv),
                "candidate_identity_summary": str(identity_summary_json),
                "identity_release_policy": str(identity_release_policy),
                "independent_rule_structure_branch": str(structure_branch_csv),
                "independent_rule_structure_branch_summary": str(structure_branch_summary_json),
                "pubchem_local_cache_hits": str(pubchem_hits_csv),
                "public_msms_library_manifest": str(public_library_manifest),
                "public_msms_library_matches": (
                    str(effective_library_matches) if effective_library_matches else ""
                ),
                "candidate_literature_matches": str(literature_matches_csv),
                "candidate_literature_manifest": str(literature_manifest),
                "literature_ms_evidence_union": str(literature_ms_union_csv) if literature_ms_union_csv else "",
                "literature_ms_evidence_union_manifest": (
                    str(literature_ms_union_manifest) if literature_ms_union_manifest else ""
                ),
                "feature_literature_ms_matches": str(literature_ms_matches_csv),
                "feature_literature_ms_match_summary": str(literature_ms_summary),
                "substance_reference_evidence": str(substance_reference_csv),
                "substance_reference_summary": str(substance_reference_summary),
            },
            "scientific_gates_executed": False,
            "final_reporting_executed": False,
            "hard_rule": (
                "Checkpoint approval permits deterministic scientific gates to run; it never promotes, "
                "confirms, or rewrites a candidate identity."
            ),
        }
        checkpoint_path = args.out_dir / "identity_evidence_checkpoint_manifest.json"
        checkpoint_path.write_text(
            json.dumps(checkpoint_manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(checkpoint_manifest, ensure_ascii=False, indent=2))
        return 0

    precursor_dir = args.out_dir / "04b_precursor_adduct_audit"
    precursor_csv = precursor_dir / "precursor_adduct_audit.csv"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "audit_precursor_adduct_consistency.py"),
                "--candidates",
                str(master_csv),
                "--out",
                str(precursor_csv),
                "--polarity",
                args.polarity,
            ],
            precursor_dir,
            "04b_precursor_adduct_audit",
        )
    )
    require_file(precursor_csv, "precursor_adduct_audit")

    ms_identity_dir = args.out_dir / "04c_ms1_ms2_identity_consistency"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "audit_ms1_ms2_identity_consistency.py"),
                "--candidates",
                str(master_csv),
                "--features",
                str(effective_feature_ms2_link_audit),
                "--adduct-audit",
                str(precursor_csv),
                "--out-dir",
                str(ms_identity_dir),
                "--fragment-tol",
                str(args.fragment_tolerance_da),
            ],
            ms_identity_dir,
            "04c_ms1_ms2_identity_consistency",
        )
    )
    ms_identity_csv = ms_identity_dir / "ms1_ms2_identity_consistency_audit.csv"
    require_file(ms_identity_csv, "ms1_ms2_identity_audit")

    plant_tissue_dir = args.out_dir / "04d_plant_tissue_plausibility"
    plant_tissue_cmd = [
        sys.executable,
        str(SCRIPTS / "build_plant_tissue_plausibility_gate.py"),
        "--candidates",
        str(master_csv),
        "--route",
        str(analysis_route_path),
        "--out-dir",
        str(plant_tissue_dir),
        "--max-ppm",
        str(args.ppm),
    ]
    if merged_target_audit_csv and merged_target_audit_csv.exists():
        plant_tissue_cmd.extend(["--literature-targets", str(merged_target_audit_csv)])
    steps.append(run_step(plant_tissue_cmd, plant_tissue_dir, "04d_plant_tissue_plausibility"))
    plant_tissue_csv = plant_tissue_dir / "plant_tissue_plausibility_gate.csv"
    require_file(plant_tissue_csv, "plant_tissue_plausibility_gate")

    coelution_dir = args.out_dir / "04e_peak_coelution_isomer_gate"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "build_peak_coelution_isomer_gate.py"),
                "--candidates",
                str(master_csv),
                "--out-dir",
                str(coelution_dir),
            ],
            coelution_dir,
            "04e_peak_coelution_isomer_gate",
        )
    )
    coelution_csv = coelution_dir / "peak_coelution_isomer_gate.csv"
    require_file(coelution_csv, "peak_coelution_isomer_gate")

    paper_gap_dir = args.out_dir / "05_paper_gap_audit"
    paper_gap_cmd = [
        sys.executable,
        str(SCRIPTS / "build_paper_gap_audit.py"),
        "--candidates",
        str(master_csv),
        "--out-dir",
        str(paper_gap_dir),
    ]
    for flag, path in [
        ("--standards", args.standards),
        ("--dad-pda", args.dad_pda),
        ("--blank-qc-summary", args.blank_qc_summary),
        ("--vendor-status", args.vendor_status),
        ("--vendor-manifest", args.vendor_manifest),
    ]:
        if path and path.exists():
            paper_gap_cmd.extend([flag, str(path)])
    steps.append(run_step(paper_gap_cmd, paper_gap_dir, "05_paper_gap_audit"))
    paper_gap_csv = paper_gap_dir / "paper_gap_audit.csv"
    require_file(paper_gap_csv, "paper_gap_audit")

    blank_qc_gate_dir = args.out_dir / "06_blank_qc_main_table_gate"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "apply_blank_qc_main_table_gate.py"),
                "--candidates",
                str(master_csv),
                "--paper-gap-audit",
                str(paper_gap_csv),
                "--out-dir",
                str(blank_qc_gate_dir),
            ],
            blank_qc_gate_dir,
            "06_blank_qc_main_table_gate",
        )
    )
    gated_master_csv = blank_qc_gate_dir / "final_master_blank_qc_gated.csv"
    require_file(gated_master_csv, "blank_qc_gated_master")
    master_csv = gated_master_csv

    human_review_dir = args.out_dir / "06b_human_like_candidate_review"
    human_review_cmd = [
        sys.executable,
        str(SCRIPTS / "build_human_like_candidate_review.py"),
        "--master",
        str(master_csv),
        "--out-dir",
        str(human_review_dir),
        "--same-peak-audit",
        str(same_peak_csv),
    ]
    if effective_peak_evidence:
        human_review_cmd.extend(["--peak-evidence", str(effective_peak_evidence)])
    if args.standards:
        human_review_cmd.append("--standards-available")
    if args.blank_qc_summary:
        human_review_cmd.append("--blank-qc-available")
    if args.rt_library or args.standards:
        human_review_cmd.append("--rt-anchor-available")
    steps.append(run_step(human_review_cmd, human_review_dir, "06b_human_like_candidate_review"))
    human_reviewed_master_csv = human_review_dir / "human_like_reviewed_master.csv"
    human_decisions_csv = human_review_dir / "human_like_candidate_decisions.csv"
    human_review_summary_json = human_review_dir / "human_like_candidate_review_summary.json"
    require_file(human_reviewed_master_csv, "human_like_reviewed_master")
    require_file(human_decisions_csv, "human_like_candidate_decisions")
    require_file(human_review_summary_json, "human_like_candidate_review_summary")
    human_review_summary = read_json(human_review_summary_json)
    master_rows = publish_final_master(human_reviewed_master_csv, final_master_csv)
    master_csv = final_master_csv

    standard_priority_dir = args.out_dir / "07_standard_priority_list"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "build_standard_priority_list.py"),
                "--paper-gap-audit",
                str(paper_gap_csv),
                "--out-dir",
                str(standard_priority_dir),
            ],
            standard_priority_dir,
            "07_standard_priority_list",
        )
    )
    standard_priority_csv = standard_priority_dir / "standard_priority_list.csv"
    require_file(standard_priority_csv, "standard_priority_list")

    final_tables_dir = args.out_dir / "08_final_reporting_tables"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "split_final_reporting_tables.py"),
                "--master",
                str(master_csv),
                "--out-dir",
                str(final_tables_dir),
            ],
            final_tables_dir,
            "08_final_reporting_tables",
        )
    )
    final_tables_summary_json = final_tables_dir / "final_reporting_tables_summary.json"
    require_file(final_tables_summary_json, "final_reporting_tables_summary")
    final_tables_summary = read_json(final_tables_summary_json)
    final_main_csv = final_tables_dir / "manuscript_main_tentative.csv"
    final_supplementary_csv = final_tables_dir / "supplementary_review.csv"
    final_do_not_report_csv = final_tables_dir / "do_not_report.csv"
    curation_gap_csv = final_tables_dir / "curation_gap_audit.csv"
    final_all_rows_csv = final_tables_dir / "all_rows_with_final_reporting_category.csv"
    require_file(final_main_csv, "manuscript_main_tentative_table")
    require_file(final_supplementary_csv, "supplementary_review_table")
    require_file(final_do_not_report_csv, "do_not_report_table")
    require_file(curation_gap_csv, "curation_gap_audit")
    require_file(final_all_rows_csv, "final_all_rows_with_reporting_category")

    review_priority_dir = args.out_dir / "08b_review_priority_queue"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "build_review_priority_queue.py"),
                "--candidates",
                str(final_supplementary_csv),
                "--out-dir",
                str(review_priority_dir),
                "--target-classes",
                args.target_classes,
            ],
            review_priority_dir,
            "08b_review_priority_queue",
        )
    )
    review_priority_csv = review_priority_dir / "review_priority_queue.csv"
    review_priority_p1_csv = review_priority_dir / "review_priority_p1.csv"
    review_priority_summary_json = review_priority_dir / "review_priority_summary.json"
    require_file(review_priority_csv, "review_priority_queue")
    require_file(review_priority_p1_csv, "review_priority_p1")
    require_file(review_priority_summary_json, "review_priority_summary")

    final_image_dir = args.out_dir / "09_final_table_image"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "render_final_paper_table_image.py"),
                "--final-table",
                str(final_all_rows_csv),
                "--out-dir",
                str(final_image_dir),
                "--max-rows",
                "16",
            ],
            final_image_dir,
            "09_final_table_image",
        )
    )
    final_table_png = final_image_dir / "final_reporting_table.png"
    final_table_image_csv = final_image_dir / "final_reporting_table_image_source.csv"
    require_file(final_table_png, "final_reporting_table_png")
    require_file(final_table_image_csv, "final_reporting_table_image_source")

    manuscript_text_dir = args.out_dir / "10_manuscript_text"
    steps.append(
        run_step(
            [
                sys.executable,
                str(SCRIPTS / "generate_manuscript_text.py"),
                "--main-table",
                str(final_main_csv),
                "--supplementary",
                str(final_supplementary_csv),
                "--missing-targets",
                str(curation_gap_csv),
                "--out",
                str(manuscript_text_dir / "manuscript_methods_results_draft.md"),
            ],
            manuscript_text_dir,
            "10_manuscript_text",
        )
    )
    manuscript_text_md = manuscript_text_dir / "manuscript_methods_results_draft.md"
    require_file(manuscript_text_md, "manuscript_text_draft")

    rt_alignment_csv: Path | None = None
    rt_alignment_summary: Path | None = None
    if args.rt_library or args.standards:
        rt_dir = args.out_dir / "11_rt_alignment"
        rt_cmd = [
            sys.executable,
            str(SCRIPTS / "check_rt_alignment.py"),
            "--observed",
            str(master_csv),
            "--out-dir",
            str(rt_dir),
        ]
        if args.rt_library:
            rt_cmd.extend(["--rt-library", str(args.rt_library)])
        if args.standards:
            rt_cmd.extend(["--standard-runs", str(args.standards)])
        steps.append(run_step(rt_cmd, rt_dir, "11_rt_alignment"))
        rt_alignment_csv = rt_dir / "rt_alignment_checks.csv"
        rt_alignment_summary = rt_dir / "rt_alignment_report.md"
        require_file(rt_alignment_csv, "rt_alignment_audit")
        require_file(rt_alignment_summary, "rt_alignment_summary")

    manual_gap_rows: list[dict[str, Any]] = []
    if args.manual_targets and manual_backsearch_csv:
        manual_gap_rows = build_manual_target_false_negative_audit(
            manual_targets=read_csv(args.manual_targets),
            target_backsearch_rows=read_csv(manual_backsearch_csv),
            master_rows=master_rows,
            ppm=args.ppm,
            rt_tolerance_min=0.25,
        )
        write_csv(args.out_dir / "manual_target_false_negative_audit.csv", manual_gap_rows)

    count_ladder = [
        {
            "metric": "input_chromatographic_feature_rows",
            "count": feature_summary["counts"].get(
                "input_chromatographic_feature_rows", feature_summary["counts"].get("input_feature_spectra_total", 0)
            ),
        },
        {
            "metric": "features_with_linked_ms2",
            "count": feature_summary["counts"].get(
                "features_with_linked_ms2", feature_summary["counts"].get("features_with_min_ms2_peaks_screened", 0)
            ),
        },
        {"metric": "fresh_initial_screening_rows", "count": len(feature_rows)},
        {"metric": "ms2_acquisition_gap_features", "count": acquisition_gap_summary.get("acquisition_gap_features", 0)},
        {"metric": "ms2_acquisition_priority_A", "count": min(int(acquisition_gap_summary.get("acquisition_gap_features", 0) or 0), 50)},
        {"metric": "isotope_adduct_feature_groups", "count": group_summary.get("feature_groups", 0)},
        {"metric": "strict_ms1_ms2_same_peak_pass", "count": same_peak_summary.get("strict_same_peak_pass", 0)},
        {"metric": "refined_rows", "count": refined_summary.get("refined_rows", 0)},
    ]
    for tier, count in count_values(master_rows, "manuscript_tier").items():
        count_ladder.append({"metric": f"tier:{tier}", "count": count})
    for level, count in count_values(master_rows, "assigned_name_level").items():
        count_ladder.append({"metric": f"assigned_name_level:{level}", "count": count})
    for call, count in count_values(master_rows, "human_like_call").items():
        count_ladder.append({"metric": f"human_like_call:{call}", "count": count})
    for level, count in count_values(master_rows, "human_like_name_level").items():
        count_ladder.append({"metric": f"human_like_name_level:{level}", "count": count})
    for status, count in count_values(master_rows, "substance_reference_status").items():
        count_ladder.append({"metric": f"substance_reference_status:{status}", "count": count})
    count_ladder.extend(
        [
            {
                "metric": "substance_reference:pubchem_entity_rows",
                "count": sum(bool(str(row.get("substance_pubchem_cid", "")).strip()) for row in master_rows),
            },
            {
                "metric": "substance_reference:strong_experimental_library_rows",
                "count": sum(row.get("substance_library_reference_status") == "strong_experimental_match" for row in master_rows),
            },
            {
                "metric": "substance_reference:literature_discovery_rows",
                "count": sum(bool(str(row.get("substance_literature_doi", "")).strip()) for row in master_rows),
            },
            {
                "metric": "substance_reference:chemical_literature_evidence_rows",
                "count": sum(row.get("substance_literature_evidence_status") == "chemical_fields_extracted" for row in master_rows),
            },
        ]
    )
    for key in ["manuscript_main_tentative", "supplementary_review", "do_not_report"]:
        count_ladder.append({"metric": f"final_reporting_category:{key}", "count": final_tables_summary.get(key, 0)})
    for call, count in count_values(manual_gap_rows, "final_manual_coverage_call").items():
        count_ladder.append({"metric": f"manual_target_coverage:{call}", "count": count})
    count_ladder_csv = args.out_dir / "final_count_ladder.csv"
    write_csv(count_ladder_csv, count_ladder)

    manual_gap_counts = count_values(manual_gap_rows, "final_manual_coverage_call")
    raw_recovered_missing = int(manual_gap_counts.get("manual_target_raw_recovered_but_missing_from_final_master", 0))
    present_not_named = int(manual_gap_counts.get("manual_target_present_but_not_named", 0))
    controller_dir = args.out_dir / "99_postflight_strict_landing_audits" / "route_controllers"
    landing_ledger = build_landing_ledger(
        [
            ("mdmsp_input", args.mdmsp, True),
            ("mgf_input_for_auto_feature_ms2_link", args.mgf, bool(args.mgf)),
            ("mzml_input_for_auto_eic_peak_evidence", args.mzml, bool(args.mzml)),
            ("route_or_high_recall_targets", effective_targets, bool(effective_targets)),
            ("raw_feature_universe", args.raw_feature_universe, bool(args.raw_feature_universe)),
            ("manual_targets", args.manual_targets, bool(args.manual_targets)),
            ("manual_target_backsearch", manual_backsearch_csv, bool(args.manual_targets)),
            ("independent_full_raw_target_rescue", independent_target_backsearch_csv, bool(effective_targets and args.raw_feature_universe)),
            ("accepted_chromatographic_feature_table", accepted_feature_table, peak_first_route),
            ("openms_feature_detection_manifest", openms_feature_manifest, bool(openms_feature_manifest)),
            ("openms_feature_xml", openms_feature_xml, bool(openms_feature_xml)),
            ("feature_first_fresh_screening", feature_csv, True),
            ("feature_ms2_link_audit", effective_feature_ms2_link_audit, True),
            ("ms2_acquisition_gap_list", acquisition_gap_csv, True),
            ("ms2_targeted_acquisition_top", acquisition_top_csv, True),
            ("ms2_acquisition_gap_summary", acquisition_gap_summary_json, True),
            ("targeted_eic_rescue_audit", targeted_eic_rescue_audit, bool(targeted_eic_rescue_audit)),
            ("targeted_eic_rescue_accepted", targeted_eic_rescue_accepted, bool(targeted_eic_rescue_accepted)),
            ("candidate_mgf_from_features", candidate_mgf, bool(args.raw_feature_universe)),
            ("candidate_mgf_from_features_summary", candidate_mgf_summary, bool(args.raw_feature_universe)),
            ("candidate_to_feature_same_peak", same_peak_csv, True),
            ("isotope_adduct_grouping", group_csv, True),
            ("strict_same_peak_refinement", refined_csv, True),
            ("public_msms_library_route_manifest", public_library_manifest, True),
            ("public_msms_library_matches", effective_library_matches, bool(effective_library_matches)),
            ("independent_rule_structure_branch", structure_branch_csv, True),
            ("independent_rule_structure_branch_summary", structure_branch_summary_json, True),
            ("candidate_identity_assignment", identity_csv, True),
            ("candidate_identity_summary", identity_summary_json, True),
            ("identity_release_policy", identity_release_policy, True),
            ("candidate_literature_search", literature_matches_csv, True),
            ("candidate_literature_manifest", literature_manifest, True),
            ("bundled_literature_ms_evidence", args.literature_ms_evidence, True),
            *[
                (f"private_literature_ms_evidence_{index}", path, True)
                for index, path in enumerate(args.private_literature_ms_evidence or [], start=1)
            ],
            (
                "literature_ms_evidence_union",
                literature_ms_union_csv,
                bool(args.private_literature_ms_evidence),
            ),
            (
                "literature_ms_evidence_union_manifest",
                literature_ms_union_manifest,
                bool(args.private_literature_ms_evidence),
            ),
            ("feature_literature_ms_matches", literature_ms_matches_csv, True),
            ("feature_literature_ms_match_summary", literature_ms_summary, True),
            ("substance_reference_evidence", substance_reference_csv, True),
            ("substance_reference_summary", substance_reference_summary, True),
            ("final_master_evidence_table", master_csv, True),
            ("precursor_adduct_audit", precursor_csv, True),
            ("ms1_ms2_identity_audit", ms_identity_csv, True),
            ("plant_tissue_plausibility_gate", plant_tissue_csv, True),
            ("peak_coelution_isomer_gate", coelution_csv, True),
            ("paper_gap_audit", paper_gap_csv, True),
            ("blank_qc_main_table_gate", gated_master_csv, True),
            ("human_like_reviewed_master", human_reviewed_master_csv, True),
            ("human_like_candidate_decisions", human_decisions_csv, True),
            ("human_like_candidate_review_summary", human_review_summary_json, True),
            ("standard_priority_list", standard_priority_csv, True),
            ("final_reporting_tables_summary", final_tables_summary_json, True),
            ("final_manuscript_main_tentative_table", final_main_csv, True),
            ("final_supplementary_review_table", final_supplementary_csv, True),
            ("final_do_not_report_table", final_do_not_report_csv, True),
            ("final_all_rows_with_reporting_category", final_all_rows_csv, True),
            ("curation_gap_audit", curation_gap_csv, True),
            ("final_table_image_png", final_table_png, True),
            ("final_table_image_source", final_table_image_csv, True),
            ("manuscript_text_draft", manuscript_text_md, True),
            ("rt_alignment_audit", rt_alignment_csv, bool(args.rt_library or args.standards)),
            ("rt_alignment_summary", rt_alignment_summary, bool(args.rt_library or args.standards)),
            ("final_count_ladder", count_ladder_csv, True),
            ("manual_target_false_negative_audit", args.out_dir / "manual_target_false_negative_audit.csv" if args.manual_targets else None, bool(args.manual_targets)),
            ("library_matches_input", args.library_matches, bool(args.library_matches)),
            ("sirius_route_manifest", sirius_route_manifest, bool(args.sirius_exe or args.sirius_formulas)),
            ("sirius_feature_evidence", effective_sirius_formulas, False),
            ("sirius_feature_evidence_summary", sirius_feature_evidence_summary, False),
            ("candidate_level_peak_evidence", effective_peak_evidence, True),
            ("targeted_peak_evidence", effective_targeted_peak_evidence, bool(effective_targeted_peak_evidence)),
            ("eic_peak_image_summary", effective_eic_summary, bool(effective_eic_summary)),
            ("peakview_review", args.peakview_review, bool(args.peakview_review)),
            ("feature_cross_validation", args.feature_cross_validation, bool(args.feature_cross_validation)),
            ("standards", args.standards, bool(args.standards)),
            ("rt_library", args.rt_library, bool(args.rt_library)),
            ("dad_pda", args.dad_pda, bool(args.dad_pda)),
            ("blank_qc_summary", args.blank_qc_summary, bool(args.blank_qc_summary)),
            ("vendor_status", args.vendor_status, bool(args.vendor_status)),
            ("vendor_manifest", args.vendor_manifest, bool(args.vendor_manifest)),
        ]
    )
    landing_blockers = [row for row in landing_ledger if row["required"] and row["status"] != "complete"]
    run_status = "complete"
    if landing_blockers:
        run_status = "blocked_step_not_landed"
    elif peak_evidence_closure["blockers"]:
        run_status = "blocked_peak_evidence_closure_gap"
    elif raw_recovered_missing or present_not_named:
        run_status = "blocked_manual_target_coverage_gap"

    final_manifest = {
        "status": run_status,
        "analysis_dir": str(args.analysis_dir),
        "out_dir": str(args.out_dir),
        "target_compound_classes": [value.strip() for value in args.target_classes.split(",") if value.strip()],
        "official_logic": [
            "feature-first candidate universe",
            "explicit MS1/MS2 same-feature linkage",
            "isotope/adduct grouping before counting",
            "MSI-style confidence separation; no Level 1 without standards",
            "high-score library conflicts block rather than promote exact names",
        ],
        "steps": steps,
        "outputs": {
            "master_evidence_table": str(master_csv),
            "count_ladder": str(count_ladder_csv),
            "precursor_adduct_audit": str(precursor_csv),
            "ms1_ms2_identity_audit": str(ms_identity_csv),
            "candidate_identity_assignment": str(identity_csv),
            "candidate_identity_summary": str(identity_summary_json),
            "identity_release_policy": str(identity_release_policy),
            "independent_rule_structure_branch": str(structure_branch_csv),
            "independent_rule_structure_branch_summary": str(structure_branch_summary_json),
            "pubchem_local_cache_hits": str(pubchem_hits_csv),
            "pubchem_local_cache_db": str(pubchem_cache_db),
            "public_msms_library_manifest": str(public_library_manifest),
            "public_msms_library_matches": str(effective_library_matches) if effective_library_matches else "",
            "ms2_acquisition_gap_list": str(acquisition_gap_csv),
            "ms2_targeted_acquisition_top": str(acquisition_top_csv),
            "ms2_acquisition_gap_summary": str(acquisition_gap_summary_json),
            "candidate_literature_matches": str(literature_matches_csv),
            "candidate_literature_manifest": str(literature_manifest),
            "literature_ms_evidence_union": str(literature_ms_union_csv) if literature_ms_union_csv else "",
            "literature_ms_evidence_union_manifest": (
                str(literature_ms_union_manifest) if literature_ms_union_manifest else ""
            ),
            "feature_literature_ms_matches": str(literature_ms_matches_csv),
            "feature_literature_ms_match_summary": str(literature_ms_summary),
            "substance_reference_evidence": str(substance_reference_csv),
            "substance_reference_summary": str(substance_reference_summary),
            "plant_tissue_plausibility_gate": str(plant_tissue_csv),
            "peak_coelution_isomer_gate": str(coelution_csv),
            "paper_gap_audit": str(paper_gap_csv),
            "standard_priority_list": str(standard_priority_csv),
            "human_like_reviewed_master": str(human_reviewed_master_csv),
            "human_like_candidate_decisions": str(human_decisions_csv),
            "human_like_candidate_review_summary": str(human_review_summary_json),
            "final_reporting_tables_summary": str(final_tables_summary_json),
            "manuscript_main_tentative": str(final_main_csv),
            "supplementary_review": str(final_supplementary_csv),
            "do_not_report": str(final_do_not_report_csv),
            "curation_gap_audit": str(curation_gap_csv),
            "review_priority_queue": str(review_priority_csv),
            "review_priority_p1": str(review_priority_p1_csv),
            "review_priority_summary": str(review_priority_summary_json),
            "final_table_image": str(final_table_png),
            "manuscript_text_draft": str(manuscript_text_md),
            "rt_alignment_audit": str(rt_alignment_csv) if rt_alignment_csv else "",
            "candidate_feature_spectra_mgf": str(candidate_mgf) if candidate_mgf else "",
            "sirius_route_manifest": str(sirius_route_manifest) if sirius_route_manifest else "",
            "sirius_feature_evidence": str(effective_sirius_formulas) if effective_sirius_formulas else "",
            "sirius_feature_evidence_summary": str(sirius_feature_evidence_summary) if sirius_feature_evidence_summary else "",
            "accepted_chromatographic_feature_table": str(accepted_feature_table) if accepted_feature_table else "",
            "openms_feature_detection_manifest": str(openms_feature_manifest) if openms_feature_manifest else "",
            "openms_feature_xml": str(openms_feature_xml) if openms_feature_xml else "",
            "feature_ms2_link_audit": str(effective_feature_ms2_link_audit) if effective_feature_ms2_link_audit else "",
            "targeted_eic_rescue_audit": str(targeted_eic_rescue_audit) if targeted_eic_rescue_audit else "",
            "targeted_eic_rescue_accepted": str(targeted_eic_rescue_accepted) if targeted_eic_rescue_accepted else "",
            "peak_evidence": str(effective_peak_evidence) if effective_peak_evidence else "",
            "targeted_peak_evidence": str(effective_targeted_peak_evidence) if effective_targeted_peak_evidence else "",
            "eic_peak_image_summary": str(effective_eic_summary) if effective_eic_summary else "",
            "manual_target_false_negative_audit": str(args.out_dir / "manual_target_false_negative_audit.csv") if args.manual_targets else "",
            "peakview_escalation_controller": str(controller_dir / "peakview" / "peakview_escalation_controller.json"),
            "tool_retry_controller": str(controller_dir / "tool_retry" / "tool_retry_controller.json"),
        },
        "counts": {row["metric"]: row["count"] for row in count_ladder},
        "landing_ledger": landing_ledger,
        "landing_blockers": landing_blockers,
        "final_reporting_allowed": run_status == "complete" and not peak_evidence_closure["blockers"] and not landing_blockers,
        "hard_gates": {
            "strict_entry_gate_required": True,
            "lcmsms_agent_state_required": True,
            "lcmsms_agent_state": str(args.agent_state),
            "lcmsms_agent_status": agent_state.get("status"),
            "strict_entry_gate_status": entry_gate_manifest.get("status"),
            "strict_entry_gate_manifest": str(args.entry_gate_manifest),
            "strict_entry_gate_raw_file": str(args.raw_file),
            "old_candidate_table_used_as_input": False,
            "main_table_requires_strict_same_peak": True,
            "targeted_eic_rescue_never_promotes_main": True,
            "main_table_requires_name_fragment_library_peak_agreement": True,
            "exact_name_requires_pubchem_or_strong_experimental_library_reference": True,
            "literature_discovery_alone_cannot_promote_identity": True,
            "level1_requires_standards": True,
            "without_standard_blank_qc_mode": not bool(args.standards and args.blank_qc_summary),
            "human_like_review_required_before_final_tables": True,
            "manual_targets_force_backsearch": bool(args.manual_targets),
            "manual_targets_force_target_union": bool(args.manual_targets),
            "manual_targets_auto_detected": bool(auto_manual_targets),
            "manual_targets_auto_detected_files": [str(path) for path in auto_manual_targets],
            "manual_target_raw_recovered_missing_blocks_complete_status": True,
            "candidate_level_peak_evidence_required": True,
            "candidate_level_peak_evidence_complete": peak_evidence_closure["candidate_level_peak_evidence_complete"],
            "vendor_peakview_complete": peak_evidence_closure["vendor_peakview_complete"],
            "mzml_eic_surrogate_used": peak_evidence_closure["mzml_eic_surrogate_used"],
        },
        "peak_evidence_closure": peak_evidence_closure,
        "manual_target_coverage": {
            "counts": manual_gap_counts,
            "blocking_raw_recovered_missing": raw_recovered_missing,
            "blocking_present_not_named": present_not_named,
        },
        "human_like_candidate_review": human_review_summary,
        "postflight_audits": {},
    }

    if not args.skip_postflight_audits:
        postflight_dir = args.out_dir / "99_postflight_strict_landing_audits"
        toolchain_dir = postflight_dir / "external_tool_landing"
        method_dir = postflight_dir / "method_execution_completeness"
        workflow_dir = postflight_dir / "workflow_gate_manifest"
        controller_dir = postflight_dir / "route_controllers"

        toolchain_cmd = [
            sys.executable,
            str(SCRIPTS / "preflight_analysis_toolchain.py"),
            "--out-dir",
            str(toolchain_dir),
        ]
        if args.tools_dir:
            toolchain_cmd.extend(["--tools-dir", str(args.tools_dir)])
        if args.mzml:
            toolchain_cmd.extend(["--mzml", str(args.mzml)])
        if args.mgf:
            toolchain_cmd.extend(["--mgf", str(args.mgf)])
        if effective_feature_ms2_link_audit:
            toolchain_cmd.extend(["--feature-table", str(effective_feature_ms2_link_audit)])
        if args.peakview_review:
            toolchain_cmd.extend(["--peakview-review", str(args.peakview_review)])
        toolchain_run = run_postflight(toolchain_cmd, postflight_dir / "preflight_analysis_toolchain.log")

        method_cmd = [
            sys.executable,
            str(SCRIPTS / "audit_method_execution_completeness.py"),
            "--analysis-dir",
            str(args.analysis_dir),
            "--out-dir",
            str(method_dir),
        ]
        if args.tools_dir:
            method_cmd.extend(["--tools-dir", str(args.tools_dir)])
        method_run = run_postflight(method_cmd, postflight_dir / "audit_method_execution_completeness.log")
        workflow_cmd = [
            sys.executable,
            str(SCRIPTS / "build_workflow_gate_manifest.py"),
            "--analysis-dir",
            str(args.analysis_dir),
            "--out-dir",
            str(workflow_dir),
            "--strict-final",
            "--high-recall-required",
            "--independent-discovery-required",
            "--feature-table-required",
        ]
        if args.manual_targets:
            workflow_cmd.extend(["--manual-targets-present", "--beyond-manual-required"])
        if args.peakview_required:
            workflow_cmd.append("--peakview-required")
        workflow_run = run_postflight(workflow_cmd, postflight_dir / "build_workflow_gate_manifest.log")

        controller_cmd = [
            sys.executable,
            str(SCRIPTS / "run_peakview_escalation_controller.py"),
            "--analysis-dir",
            str(args.analysis_dir),
            "--out-dir",
            str(controller_dir / "peakview"),
            "--candidates",
            str(master_csv),
        ]
        if args.raw_file:
            controller_cmd.extend(["--raw-wiff", str(args.raw_file)])
        if args.mzml:
            controller_cmd.extend(["--mzml", str(args.mzml)])
        if args.peakview_review:
            controller_cmd.extend(["--peakview-review", str(args.peakview_review)])
        if args.tools_dir:
            controller_cmd.extend(["--tools-dir", str(args.tools_dir)])
        if args.postflight_peakview_max_candidates:
            controller_cmd.extend(["--max-candidates", str(args.postflight_peakview_max_candidates)])
        if not args.postflight_run_sciex_converter_probe:
            controller_cmd.append("--skip-sciex-converter-probe")
        controller_run = run_postflight(controller_cmd, postflight_dir / "run_peakview_escalation_controller.log")

        retry_cmd = [
            sys.executable,
            str(SCRIPTS / "run_tool_retry_controller.py"),
            "--out-dir",
            str(controller_dir / "tool_retry"),
        ]
        if args.mgf:
            retry_cmd.extend(["--mgf", str(args.mgf)])
        if args.mzml:
            retry_cmd.extend(["--mzml", str(args.mzml)])
        if args.tools_dir:
            retry_cmd.extend(["--tools-dir", str(args.tools_dir)])
        if args.mzmine_app_dir:
            retry_cmd.extend(["--mzmine-app-dir", str(args.mzmine_app_dir)])
        if args.java:
            retry_cmd.extend(["--java", str(args.java)])
        if args.javac:
            retry_cmd.extend(["--javac", str(args.javac)])
        if args.sirius_exe:
            retry_cmd.extend(["--sirius-exe", str(args.sirius_exe)])
        if effective_sirius_formulas:
            retry_cmd.append("--skip-sirius")
        retry_cmd.extend(["--ion-type", "[M+H]+" if args.polarity == "POS" else "[M-H]-"])
        retry_run = run_optional_tool_retries(
            args.postflight_tool_retries, retry_cmd,
            postflight_dir / "run_tool_retry_controller.log",
            controller_dir / "tool_retry" / "tool_retry_controller.json",
        )

        method_summary_path = method_dir / "method_execution_completeness.json"
        workflow_summary_path = workflow_dir / "workflow_gate_manifest_summary.json"
        toolchain_summary_path = toolchain_dir / "external_tool_landing" / "external_tool_landing_summary.json"
        toolchain_ledger_path = toolchain_dir / "external_tool_landing" / "external_tool_landing_ledger.csv"
        method_summary = read_json(method_summary_path) if method_summary_path.exists() else {}
        workflow_summary = read_json(workflow_summary_path) if workflow_summary_path.exists() else {}
        toolchain_summary = read_json(toolchain_summary_path) if toolchain_summary_path.exists() else {}
        external_tool_landing_blockers = collect_external_tool_landing_blockers(
            toolchain_ledger_path,
            peakview_required=args.peakview_required,
        )
        method_rows = method_summary.get("rows", [])
        method_status_counts: dict[str, int] = {}
        for row in method_rows:
            row_status = str(row.get("status", "unknown"))
            method_status_counts[row_status] = method_status_counts.get(row_status, 0) + 1

        final_manifest["postflight_audits"] = {
            "external_tool_landing": {
                "run": toolchain_run,
                "json": str(toolchain_summary_path),
                "csv": str(toolchain_ledger_path),
                "summary": toolchain_summary,
                "blockers": external_tool_landing_blockers,
            },
            "method_execution_completeness": {
                "run": method_run,
                "json": str(method_summary_path),
                "csv": str(method_dir / "method_execution_completeness.csv"),
                "complete_count": method_summary.get("complete_count", 0),
                "usable_or_complete_count": method_summary.get("usable_or_complete_count", 0),
                "method_count": method_summary.get("method_count", 0),
                "average_score_required_methods": method_summary.get("average_score_required_methods", 0),
                "status_counts": method_status_counts,
                "blocking_or_weak_methods": [
                    {
                        "method": row.get("method", ""),
                        "status": row.get("status", ""),
                        "missing_or_weak": row.get("missing_or_weak", ""),
                    }
                    for row in method_rows
                    if row.get("status") in {"missing_required", "incomplete"}
                ],
            },
            "workflow_gate_manifest": {
                "run": workflow_run,
                "json": str(workflow_summary_path),
                "csv": str(workflow_dir / "workflow_gate_manifest.csv"),
                "summary": workflow_summary,
            },
            "route_controllers": {
                "peakview_escalation_controller": {
                    "run": controller_run,
                    "json": str(controller_dir / "peakview" / "peakview_escalation_controller.json"),
                },
                "tool_retry_controller": {
                    "run": retry_run,
                    "json": str(controller_dir / "tool_retry" / "tool_retry_controller.json"),
                },
            },
        }
        blocked_count = int(workflow_summary.get("blocked_count") or 0)
        postflight_blockers: list[Any] = []
        if external_tool_landing_blockers:
            postflight_blockers.extend(external_tool_landing_blockers)
        if blocked_count:
            postflight_blockers.extend(workflow_summary.get("blocked_statuses", []))
        if external_tool_landing_blockers:
            final_manifest["status"] = "blocked_postflight_external_tool_landing"
            final_manifest["postflight_blockers"] = postflight_blockers
            final_manifest["final_reporting_allowed"] = False
        if blocked_count:
            final_manifest["status"] = "blocked_postflight_workflow_gate"
            final_manifest["postflight_blockers"] = postflight_blockers
            final_manifest["final_reporting_allowed"] = False
        elif run_status == "complete" and not external_tool_landing_blockers:
            final_manifest["status"] = "complete_postflight_verified"
            final_manifest["postflight_blockers"] = []
            final_manifest["final_reporting_allowed"] = True

    (args.out_dir / "final_pipeline_manifest.json").write_text(
        json.dumps(final_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(final_manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
