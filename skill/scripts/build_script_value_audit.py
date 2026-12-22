#!/usr/bin/env python
"""Audit whether each Skill script has runtime, artifact, and accuracy value evidence."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from build_script_role_catalog import build_catalog


SUCCESS_STATUSES = {"pass", "complete", "complete_postflight_verified", "usable_partial"}
OUTPUT_FLAGS = {"--out-dir", "--out", "--output"}
MAINTENANCE_SCRIPTS = {
    "audit_skill_scripts.py",
    "audit_skill_strictness.py",
    "build_script_role_catalog.py",
    "build_script_value_audit.py",
}


def read_json(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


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


def iter_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_strings(item)


def script_name(command: list[Any]) -> str:
    for item in command[1:3]:
        text = str(item or "")
        if text.lower().endswith(".py"):
            return Path(text).name
    return ""


def output_paths(command: list[Any]) -> list[Path]:
    outputs: list[Path] = []
    for index, item in enumerate(command[:-1]):
        flag = str(item)
        if flag in OUTPUT_FLAGS or flag.startswith("--out-"):
            text = str(command[index + 1] or "").strip()
            if text:
                outputs.append(Path(text))
    return outputs


def command_paths(command: list[Any]) -> list[Path]:
    paths: list[Path] = []
    for item in command[2:]:
        text = str(item or "").strip()
        if not text or text.startswith("--"):
            continue
        if "\\" in text or "/" in text:
            paths.append(Path(text))
    return paths


def path_is_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


@lru_cache(maxsize=512)
def artifact_stats_for_path(path_text: str) -> tuple[tuple[str, int], ...]:
    path = Path(path_text)
    files: dict[str, Path] = {}
    if path.is_file():
        files[str(path.resolve())] = path
    elif path.is_dir():
        for item in path.rglob("*"):
            if item.is_file() and item.suffix.lower() != ".log":
                files[str(item.resolve())] = item
    output: list[tuple[str, int]] = []
    for key, item in files.items():
        try:
            output.append((key, item.stat().st_size))
        except OSError:
            continue
    return tuple(output)


def artifact_stats(paths: list[Path]) -> tuple[int, int, list[str]]:
    files: dict[str, Path] = {}
    for path in paths:
        for key, _size in artifact_stats_for_path(str(path.resolve())):
            files[key] = Path(key)
    total_bytes = 0
    names: list[str] = []
    for item in files.values():
        try:
            total_bytes += item.stat().st_size
        except OSError:
            continue
        if len(names) < 8:
            names.append(item.name)
    return len(files), total_bytes, names


def project_reference_counts(project_dir: Path, scripts: list[str]) -> dict[str, dict[str, int]]:
    counts = {name: {"code": 0, "tests": 0, "docs": 0} for name in scripts}
    roots = [project_dir / "skill", project_dir / "app", project_dir / "packaging"]
    files: list[Path] = []
    for root in roots:
        if root.exists():
            files.extend(path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in {".py", ".md", ".ps1"})
    files.extend(path for path in [project_dir / "README.md"] if path.exists())
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        is_test = "tests" in {part.lower() for part in path.parts}
        is_doc = path.suffix.lower() == ".md"
        for name in scripts:
            if path.name == name:
                continue
            hits = text.count(name)
            if not hits:
                continue
            key = "tests" if is_test else "docs" if is_doc else "code"
            counts[name][key] += hits
    return counts


def normalized_dataset_key(value: str | Path) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(Path(text).expanduser().resolve()).replace("/", "\\").lower()
    except OSError:
        return text.replace("/", "\\").lower()


def collect_invocations(final_manifests: list[Path], run_records: list[Path]) -> tuple[list[dict[str, Any]], set[str]]:
    invocations: list[dict[str, Any]] = []
    dataset_keys: set[str] = set()
    analysis_to_dataset: dict[str, str] = {}
    run_payloads: list[tuple[Path, dict[str, Any]]] = []
    for record_path in run_records:
        record = read_json(record_path)
        if not record:
            continue
        request = record.get("request") if isinstance(record.get("request"), dict) else {}
        raw_key = normalized_dataset_key(str(request.get("raw_file") or ""))
        analysis_key = normalized_dataset_key(str(request.get("analysis_dir") or ""))
        dataset_key = raw_key or analysis_key or normalized_dataset_key(record_path.parent)
        if dataset_key:
            dataset_keys.add(dataset_key)
        if analysis_key and dataset_key:
            analysis_to_dataset[analysis_key] = dataset_key
        run_payloads.append((record_path, record))
    for manifest_path in final_manifests:
        manifest = read_json(manifest_path)
        if not manifest:
            continue
        analysis_key = normalized_dataset_key(str(manifest.get("analysis_dir") or manifest_path.parent))
        dataset_key = next(
            (raw_key for root, raw_key in analysis_to_dataset.items() if analysis_key == root or analysis_key.startswith(root + "\\")),
            analysis_key,
        )
        if not run_payloads and dataset_key:
            dataset_keys.add(dataset_key)
        steps = manifest.get("steps") if isinstance(manifest.get("steps"), list) else []
        later_inputs: list[list[Path]] = [command_paths(list(step.get("command") or [])) for step in steps]
        final_paths = [Path(text) for text in iter_strings({"outputs": manifest.get("outputs"), "landing": manifest.get("landing_ledger")}) if "\\" in text or "/" in text]
        for index, step in enumerate(steps):
            command = list(step.get("command") or [])
            name = script_name(command)
            if not name:
                continue
            outputs = output_paths(command)
            file_count, total_bytes, names = artifact_stats(outputs)
            downstream = 0
            for inputs in later_inputs[index + 1 :]:
                if any(any(path == output or path_is_within(path, output) for output in outputs) for path in inputs):
                    downstream += 1
            final_refs = sum(any(path == output or path_is_within(path, output) for output in outputs) for path in final_paths)
            invocations.append(
                {
                    "script": name,
                    "dataset": dataset_key,
                    "status": str(step.get("status") or ""),
                    "step": str(step.get("step") or ""),
                    "artifact_file_count": file_count,
                    "artifact_bytes": total_bytes,
                    "artifact_examples": names,
                    "downstream_consumers": downstream,
                    "final_references": final_refs,
                }
            )
    for record_path, record in run_payloads:
        request = record.get("request") if isinstance(record.get("request"), dict) else {}
        dataset_key = normalized_dataset_key(str(request.get("raw_file") or request.get("analysis_dir") or record_path.parent))
        commands = record.get("commands") if isinstance(record.get("commands"), list) else []
        for index, raw_command in enumerate(commands):
            command = list(raw_command) if isinstance(raw_command, list) else []
            name = script_name(command)
            if not name:
                continue
            outputs = output_paths(command)
            file_count, total_bytes, names = artifact_stats(outputs)
            later_inputs = [command_paths(list(item)) for item in commands[index + 1 :] if isinstance(item, list)]
            downstream = sum(
                any(any(path == output or path_is_within(path, output) for output in outputs) for path in inputs)
                for inputs in later_inputs
            )
            invocations.append(
                {
                    "script": name,
                    "dataset": dataset_key,
                    "status": "complete" if file_count else "recorded_no_artifact",
                    "step": "desktop_controller",
                    "artifact_file_count": file_count,
                    "artifact_bytes": total_bytes,
                    "artifact_examples": names,
                    "downstream_consumers": downstream,
                    "final_references": 0,
                }
            )
    return invocations, dataset_keys


def benchmark_metrics(paths: list[Path]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for path in paths:
        data = read_json(path)
        for key in [
            "targets_total",
            "openms_peak_detected",
            "strict_same_peak_ms1_ms2",
            "strict_recovery_with_diagnostic",
            "targeted_eic_rescue",
            "independent_family_match",
            "independent_exact_name_match",
            "post_manual_family_visible",
            "post_manual_exact_name_visible",
        ]:
            if isinstance(data.get(key), int):
                merged[key] = max(merged.get(key, 0), int(data[key]))
    return merged


def module_accuracy_evidence(module: str, metrics: dict[str, int]) -> str:
    total = metrics.get("targets_total", 0)
    if not total:
        return "no_fixed_target_benchmark_supplied"
    if module == "feature_extraction":
        return f"fixed_targets={total};openms_peak_detected={metrics.get('openms_peak_detected', 0)}"
    if module == "peak_evidence":
        return f"targeted_eic_rescue={metrics.get('targeted_eic_rescue', 0)};strict_same_peak={metrics.get('strict_same_peak_ms1_ms2', 0)}"
    if module == "target_backsearch":
        return f"post_manual_exact_visible={metrics.get('post_manual_exact_name_visible', 0)};circular_display_not_independent_accuracy"
    if module == "identity_annotation":
        return f"independent_exact={metrics.get('independent_exact_name_match', 0)};independent_family={metrics.get('independent_family_match', 0)}"
    if module == "reporting":
        return "presentation_and_review_efficiency_only_no_identity_accuracy_claim"
    if module == "intake_conversion":
        return "input_integrity_and_route_correctness_not_direct_identity_accuracy"
    if module == "quality_audit":
        return "release_reliability_only_not_sample_identity_accuracy"
    if module == "orchestrator":
        return "enforces_stage_order_and_landing_not_direct_identity_accuracy"
    return "no_direct_accuracy_metric"


def contribution_rows(metrics: dict[str, int]) -> list[dict[str, Any]]:
    if not metrics.get("targets_total"):
        return []
    total = metrics["targets_total"]
    peaks = metrics.get("openms_peak_detected", 0)
    strict = metrics.get("strict_same_peak_ms1_ms2", 0)
    rescue = metrics.get("targeted_eic_rescue", 0)
    exact = metrics.get("independent_exact_name_match", 0)
    post_manual = metrics.get("post_manual_exact_name_visible", 0)
    return [
        {"stage": "feature_detection", "input_targets": total, "output_targets": peaks, "stage_loss": total - peaks, "evidence_type": "observed_fixed_benchmark"},
        {"stage": "strict_ms1_ms2_linkage", "input_targets": peaks, "output_targets": strict, "stage_loss": peaks - strict, "evidence_type": "observed_fixed_benchmark"},
        {"stage": "targeted_eic_rescue", "input_targets": total - peaks, "output_targets": rescue, "stage_loss": max(total - peaks - rescue, 0), "evidence_type": "observed_fixed_benchmark"},
        {"stage": "independent_identity_naming", "input_targets": strict, "output_targets": exact, "stage_loss": max(strict - exact, 0), "evidence_type": "observed_fixed_benchmark"},
        {"stage": "manual_target_name_merge", "input_targets": total, "output_targets": post_manual, "stage_loss": max(total - post_manual, 0), "evidence_type": "circular_visibility_only_not_accuracy"},
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-dir", required=True, type=Path)
    parser.add_argument("--project-dir", type=Path)
    parser.add_argument("--final-manifest", action="append", type=Path, default=[])
    parser.add_argument("--run-record", action="append", type=Path, default=[])
    parser.add_argument("--benchmark-summary", action="append", type=Path, default=[])
    parser.add_argument("--min-independent-datasets-before-archive", type=int, default=3)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    project_dir = (args.project_dir or args.skill_dir.parent).resolve()
    static_rows = build_catalog(args.skill_dir)
    scripts = [str(row["script"]) for row in static_rows]
    refs = project_reference_counts(project_dir, scripts)
    invocations, dataset_keys = collect_invocations(args.final_manifest, args.run_record)
    metrics = benchmark_metrics(args.benchmark_summary)
    by_script: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for invocation in invocations:
        by_script[str(invocation["script"])].append(invocation)

    rows: list[dict[str, Any]] = []
    for static in static_rows:
        name = str(static["script"])
        runtime = by_script.get(name, [])
        invoked = bool(runtime)
        successful = sum(str(item["status"]) in SUCCESS_STATUSES for item in runtime)
        artifact_files = sum(int(item["artifact_file_count"]) for item in runtime)
        artifact_bytes = sum(int(item["artifact_bytes"]) for item in runtime)
        downstream = sum(int(item["downstream_consumers"]) for item in runtime)
        final_refs = sum(int(item["final_references"]) for item in runtime)
        reference_total = sum(refs[name].values())
        if invoked and successful and artifact_files and (downstream or final_refs):
            value_status = "runtime_proven_downstream_value"
            score = 100
        elif invoked and artifact_files:
            value_status = "runtime_proven_supporting_value"
            score = 80
        elif invoked:
            value_status = "invoked_without_landed_artifact_review"
            score = 35
        elif name in MAINTENANCE_SCRIPTS:
            value_status = "maintenance_not_sample_route"
            score = 60
        elif reference_total or static.get("used_by_final_orchestrator") == "yes":
            value_status = "conditional_route_not_observed"
            score = 50
        else:
            value_status = "no_runtime_or_static_consumer_evidence"
            score = 10

        archive_evidence_sufficient = len(dataset_keys) >= args.min_independent_datasets_before_archive
        if value_status.startswith("runtime_proven") or name == "run_final_lcmsms_pipeline.py":
            action = "keep_runtime_proven"
        elif name in MAINTENANCE_SCRIPTS:
            action = "keep_maintenance"
        elif value_status == "conditional_route_not_observed":
            action = "keep_conditional_until_triggered"
        elif archive_evidence_sufficient and reference_total == 0:
            action = "archive_candidate_after_regression_test"
        else:
            action = "merge_or_archive_review_more_datasets_required"

        examples = sorted({example for item in runtime for example in item["artifact_examples"]})[:8]
        rows.append(
            {
                **static,
                "runtime_invoked": "yes" if invoked else "no",
                "runtime_invocation_count": len(runtime),
                "runtime_dataset_count": len({str(item["dataset"]) for item in runtime}),
                "successful_invocation_count": successful,
                "artifact_file_count": artifact_files,
                "artifact_bytes": artifact_bytes,
                "downstream_consumer_count": downstream,
                "final_artifact_reference_count": final_refs,
                "artifact_examples": ";".join(examples),
                "project_code_reference_count": refs[name]["code"],
                "test_reference_count": refs[name]["tests"],
                "documentation_reference_count": refs[name]["docs"],
                "runtime_value_status": value_status,
                "runtime_value_score": score,
                "accuracy_evidence": module_accuracy_evidence(str(static["module"]), metrics),
                "recommended_action": action,
                "archive_evidence_sufficient": "yes" if archive_evidence_sufficient else "no",
            }
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "script_runtime_value_audit.csv", rows)
    write_csv(
        args.out_dir / "script_consolidation_plan.csv",
        [
            {
                "script": row["script"],
                "module": row["module"],
                "runtime_value_status": row["runtime_value_status"],
                "runtime_value_score": row["runtime_value_score"],
                "recommended_action": row["recommended_action"],
                "consolidation_target": row["consolidation_target"],
                "accuracy_evidence": row["accuracy_evidence"],
            }
            for row in rows
        ],
    )
    contributions = contribution_rows(metrics)
    write_csv(args.out_dir / "module_accuracy_contribution.csv", contributions)
    summary = {
        "status": "complete_script_runtime_value_audit",
        "script_count": len(rows),
        "runtime_invoked_scripts": sum(row["runtime_invoked"] == "yes" for row in rows),
        "runtime_value_status_counts": dict(Counter(str(row["runtime_value_status"]) for row in rows)),
        "recommended_action_counts": dict(Counter(str(row["recommended_action"]) for row in rows)),
        "observed_manifest_count": len(args.final_manifest),
        "observed_run_record_count": len(args.run_record),
        "observed_dataset_keys": sorted(dataset_keys),
        "observed_dataset_count": len(dataset_keys),
        "minimum_independent_datasets_before_archive": args.min_independent_datasets_before_archive,
        "automatic_archive_allowed": len(dataset_keys) >= args.min_independent_datasets_before_archive,
        "fixed_benchmark_metrics": metrics,
        "hard_statement": "Compilation and documentation references do not prove runtime or accuracy value. Archive requires no active consumer and enough independent dataset evidence.",
        "outputs": {
            "value_audit": str(args.out_dir / "script_runtime_value_audit.csv"),
            "consolidation_plan": str(args.out_dir / "script_consolidation_plan.csv"),
            "module_contribution": str(args.out_dir / "module_accuracy_contribution.csv"),
        },
    }
    (args.out_dir / "script_runtime_value_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
