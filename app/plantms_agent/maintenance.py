from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .config import APP_NAME, CONFIG_SCHEMA_VERSION, AppConfig
from .external_tools import build_environment_report


ACTIVE_STATUSES = {"created", "running", "needs_user"}
INTERNAL_RUN_DIRS = {"_ui_script_catalog", "_skill_audit_selfcheck"}


@dataclass(frozen=True)
class RunGroup:
    key: str
    status: str
    updated_at: float
    wrapper_dir: str
    analysis_dir: str
    record_path: str
    protected: bool

    @property
    def paths(self) -> tuple[Path, ...]:
        unique: list[Path] = []
        for value in (self.wrapper_dir, self.analysis_dir):
            if not value:
                continue
            path = Path(value)
            if path not in unique:
                unique.append(path)
        return tuple(unique)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def discover_run_groups(run_root: Path) -> list[RunGroup]:
    run_root = run_root.resolve()
    if not run_root.exists():
        return []

    groups: list[RunGroup] = []
    referenced_analysis: set[Path] = set()
    wrapper_dirs: set[Path] = set()
    for record_path in run_root.glob("*/plantms_agent_run.json"):
        payload = _read_json(record_path)
        wrapper_dir = record_path.parent.resolve()
        request = payload.get("request") if isinstance(payload.get("request"), dict) else {}
        analysis_value = str(request.get("analysis_dir") or "").strip()
        analysis_dir = Path(analysis_value).resolve() if analysis_value else wrapper_dir
        if not _is_within(analysis_dir, run_root):
            analysis_dir = wrapper_dir
        referenced_analysis.add(analysis_dir)
        wrapper_dirs.add(wrapper_dir)
        status = str(payload.get("status") or "unknown")
        updated_at = float(payload.get("updated_at") or record_path.stat().st_mtime)
        groups.append(
            RunGroup(
                key=str(payload.get("run_id") or wrapper_dir.name),
                status=status,
                updated_at=updated_at,
                wrapper_dir=str(wrapper_dir),
                analysis_dir=str(analysis_dir),
                record_path=str(record_path),
                protected=status in ACTIVE_STATUSES,
            )
        )

    for candidate in run_root.iterdir():
        if not candidate.is_dir() or candidate.name in INTERNAL_RUN_DIRS or candidate.name.startswith("."):
            continue
        resolved = candidate.resolve()
        if resolved in wrapper_dirs or resolved in referenced_analysis:
            continue
        looks_like_analysis = any(
            (candidate / marker).exists()
            for marker in ("lcmsms_agent_state.json", "final_pipeline_v1", "final_outputs")
        )
        if not looks_like_analysis:
            continue
        groups.append(
            RunGroup(
                key=f"unindexed:{candidate.name}",
                status="unindexed_analysis",
                updated_at=candidate.stat().st_mtime,
                wrapper_dir="",
                analysis_dir=str(resolved),
                record_path="",
                protected=True,
            )
        )
    return sorted(groups, key=lambda item: (item.updated_at, item.key), reverse=True)


def plan_prune_runs(run_root: Path, keep: int = 3) -> dict[str, Any]:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    groups = discover_run_groups(run_root)
    removable: list[RunGroup] = []
    kept: list[RunGroup] = []
    ordinary_seen = 0
    for group in groups:
        if group.protected:
            kept.append(group)
            continue
        ordinary_seen += 1
        if ordinary_seen <= keep:
            kept.append(group)
        else:
            removable.append(group)
    return {
        "schema_version": 1,
        "generated_utc": utc_now(),
        "run_root": str(run_root.resolve()),
        "keep": keep,
        "kept": [asdict(item) for item in kept],
        "removable": [asdict(item) for item in removable],
        "apply_required": True,
    }


def apply_prune_plan(plan: dict[str, Any], audit_path: Path) -> dict[str, Any]:
    run_root = Path(str(plan["run_root"])).resolve()
    removed: list[str] = []
    errors: list[dict[str, str]] = []
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in plan.get("removable", []):
        values = [str(item.get("wrapper_dir") or ""), str(item.get("analysis_dir") or "")]
        for value in dict.fromkeys(value for value in values if value):
            path = Path(value).resolve()
            if path == run_root or not _is_within(path, run_root):
                errors.append({"path": str(path), "error": "unsafe_path"})
                continue
            try:
                if path.exists():
                    shutil.rmtree(path)
                    removed.append(str(path))
            except OSError as exc:
                errors.append({"path": str(path), "error": str(exc)})
    result = dict(plan)
    result.update({"applied_utc": utc_now(), "removed": removed, "errors": errors})
    audit_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_log_index(config: AppConfig, output_path: Path | None = None) -> dict[str, Any]:
    roots = [("runs", config.run_root), ("application", config.logs_dir)]
    rows: list[dict[str, Any]] = []
    for scope, root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.log"):
            try:
                stat = path.stat()
            except OSError:
                continue
            rows.append(
                {
                    "scope": scope,
                    "relative_path": str(path.relative_to(root)),
                    "bytes": stat.st_size,
                    "modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                    "sha256": _sha256(path),
                    "absolute_path": str(path),
                }
            )
    payload = {
        "schema_version": 1,
        "generated_utc": utc_now(),
        "log_count": len(rows),
        "total_bytes": sum(int(row["bytes"]) for row in rows),
        "logs": sorted(rows, key=lambda row: (row["scope"], row["relative_path"])),
    }
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _redaction_pairs(config: AppConfig) -> list[tuple[str, str]]:
    pairs = [
        (str(Path.home()), "{USER_HOME}"),
        (str(config.app_data_dir), "{APP_DATA}"),
        (str(config.run_root), "{RUN_ROOT}"),
        (str(config.skill_dir), "{SKILL_DIR}"),
        (str(config.tools_dir), "{TOOLS_DIR}"),
    ]
    return sorted(((source, target) for source, target in pairs if source), key=lambda item: len(item[0]), reverse=True)


def sanitize_text(text: str, config: AppConfig) -> str:
    sanitized = text
    for source, target in _redaction_pairs(config):
        sanitized = sanitized.replace(source, target).replace(source.replace("\\", "/"), target)
    sanitized = re.sub(r"(?i)[A-Z]:\\Users\\[^\\\r\n]+", r"{USER_HOME}", sanitized)
    return sanitized


def _sanitize_value(value: Any, config: AppConfig) -> Any:
    if isinstance(value, dict):
        return {str(key): _sanitize_value(item, config) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(item, config) for item in value]
    if isinstance(value, str):
        return sanitize_text(value, config)
    return value


def export_support_bundle(config: AppConfig, output_zip: Path) -> dict[str, Any]:
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    log_index = build_log_index(config)
    safe_index = _sanitize_value(log_index, config)
    for row in safe_index.get("logs", []):
        row.pop("absolute_path", None)

    summary = {
        "schema_version": 1,
        "generated_utc": utc_now(),
        "application": APP_NAME,
        "version": __version__,
        "python": sys.version,
        "platform": sys.platform,
        "config": _sanitize_value(
            {
                "schema_version": config.schema_version,
                "edition": config.edition,
                "skill_dir": str(config.skill_dir),
                "tools_dir": str(config.tools_dir),
                "run_root": str(config.run_root),
                "knowledge_base_dir": str(config.knowledge_base_dir),
            },
            config,
        ),
        "environment": _sanitize_value(build_environment_report(config), config),
        "runs": [
            {
                "key": group.key,
                "status": group.status,
                "updated_at": group.updated_at,
                "protected": group.protected,
            }
            for group in discover_run_groups(config.run_root)
        ],
    }
    files_written = 2
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("support/summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
        archive.writestr("support/log-index.json", json.dumps(safe_index, ensure_ascii=False, indent=2))
        for row in log_index.get("logs", []):
            path = Path(str(row.get("absolute_path") or ""))
            if not path.exists() or path.stat().st_size > 2 * 1024 * 1024:
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            arcname = f"logs/{row['scope']}/{row['relative_path']}"
            archive.writestr(arcname.replace("\\", "/"), sanitize_text(content, config))
            files_written += 1
        crash_path = config.logs_dir / "last-crash.json"
        if crash_path.exists():
            archive.writestr(
                "support/last-crash.json",
                sanitize_text(crash_path.read_text(encoding="utf-8", errors="replace"), config),
            )
            files_written += 1
    return {
        "status": "complete_support_bundle",
        "output": str(output_zip),
        "files_written": files_written,
        "raw_data_included": False,
        "paths_redacted": True,
    }


def inventory_tools(tools_dir: Path, output_path: Path) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    if tools_dir.exists():
        for path in sorted((item for item in tools_dir.rglob("*") if item.is_file()), key=lambda item: str(item).lower()):
            suffix = path.suffix.lower()
            name = path.name.lower()
            if "eula" in name or "license" in name or "copying" in name:
                category = "license_or_eula"
            elif suffix in {".exe", ".com", ".bat", ".cmd", ".ps1"}:
                category = "executable"
            elif suffix in {".dll", ".so", ".dylib"}:
                category = "library"
            elif suffix in {".zip", ".gz", ".bz2", ".7z", ".tar"}:
                category = "archive"
            else:
                category = "other"
            rows.append(
                {
                    "relative_path": str(path.relative_to(tools_dir)),
                    "bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                    "category": category,
                }
            )
    payload = {
        "schema_version": 1,
        "generated_utc": utc_now(),
        "tools_dir": "{EXTERNAL_TOOLS_DIR}",
        "file_count": len(rows),
        "total_bytes": sum(int(row["bytes"]) for row in rows),
        "category_counts": {
            category: sum(1 for row in rows if row["category"] == category)
            for category in sorted({str(row["category"]) for row in rows})
        },
        "redistribution_status": "requires_human_license_review",
        "files": rows,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def adopt_workspace_plan(config: AppConfig, workspace: Path) -> dict[str, Any]:
    workspace = workspace.resolve()
    required = [workspace / "runs", workspace / "knowledge_base"]
    missing = [str(path) for path in required if not path.exists()]
    source_config = _read_json(workspace / "config.json")
    legacy_root = workspace.parent.resolve()
    source_skill = Path(str(source_config.get("skill_dir") or "")) if source_config.get("skill_dir") else None
    source_tools = Path(str(source_config.get("tools_dir") or "")) if source_config.get("tools_dir") else None
    skill_dir = config.skill_dir if source_skill and _is_within(source_skill, legacy_root) else source_skill or config.skill_dir
    tools_dir = config.tools_dir if source_tools and _is_within(source_tools, legacy_root) else source_tools or config.tools_dir
    updates = {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "edition": source_config.get("edition", config.edition),
        "skill_dir": str(skill_dir),
        "tools_dir": str(tools_dir),
        "run_root": str(workspace / "runs"),
        "knowledge_base_dir": str(workspace / "knowledge_base"),
        "python_exe": str(config.python_exe),
        "peakview_exe": source_config.get("peakview_exe", ""),
        "msconvert_exe": source_config.get("msconvert_exe", ""),
        "mzmine_exe": source_config.get("mzmine_exe", ""),
        "sirius_exe": source_config.get("sirius_exe", ""),
        "mzmine_batch_template": source_config.get("mzmine_batch_template", ""),
        "pubchem_cache_db": str(workspace / "knowledge_base" / "pubchem_local_cache.sqlite"),
    }
    return {
        "schema_version": 1,
        "status": "ready" if not missing else "blocked_missing_workspace_components",
        "workspace": str(workspace),
        "target_config": str(config.config_path),
        "missing": missing,
        "updates": updates,
        "data_copy_required": False,
    }


def apply_adopt_workspace(config: AppConfig, plan: dict[str, Any]) -> AppConfig:
    if plan.get("status") != "ready":
        raise ValueError("workspace adoption plan is blocked")
    updated = config.with_updates(**dict(plan["updates"]))
    updated.save()
    return updated


def _write_csv_log_index(payload: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["scope", "relative_path", "bytes", "modified_utc", "sha256", "absolute_path"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(payload.get("logs", []))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PlantMS Studio maintenance and support tools")
    sub = parser.add_subparsers(dest="command", required=True)

    logs = sub.add_parser("index-logs", help="Build the unified log index")
    logs.add_argument("--output", type=Path)
    logs.add_argument("--csv", type=Path)

    support = sub.add_parser("export-support", help="Export a redacted support bundle")
    support.add_argument("--output", type=Path, required=True)

    prune = sub.add_parser("prune-runs", help="Plan or apply reference-aware run retention")
    prune.add_argument("--keep", type=int, default=3)
    prune.add_argument("--apply", action="store_true")
    prune.add_argument("--audit", type=Path)

    inventory = sub.add_parser("inventory-tools", help="Hash and classify bundled third-party tools")
    inventory.add_argument("--tools-dir", type=Path)
    inventory.add_argument("--output", type=Path, required=True)

    adopt = sub.add_parser("adopt-workspace", help="Adopt an existing workspace without copying raw data")
    adopt.add_argument("workspace", type=Path)
    adopt.add_argument("--apply", action="store_true")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    config = AppConfig.load()
    if args.command == "index-logs":
        output = args.output or config.logs_dir / "log-index.json"
        payload = build_log_index(config, output)
        if args.csv:
            _write_csv_log_index(payload, args.csv)
        result: dict[str, Any] = {"status": "complete_log_index", "output": str(output), **payload}
    elif args.command == "export-support":
        result = export_support_bundle(config, args.output)
    elif args.command == "prune-runs":
        plan = plan_prune_runs(config.run_root, keep=args.keep)
        if args.apply:
            audit = args.audit or config.logs_dir / f"prune-audit-{datetime.now():%Y%m%d-%H%M%S}.json"
            result = apply_prune_plan(plan, audit)
        else:
            result = plan
    elif args.command == "inventory-tools":
        result = inventory_tools(args.tools_dir or config.tools_dir, args.output)
    elif args.command == "adopt-workspace":
        result = adopt_workspace_plan(config, args.workspace)
        if args.apply:
            updated = apply_adopt_workspace(config, result)
            result = {**result, "status": "complete_workspace_adoption", "saved_config": str(updated.config_path)}
    else:
        raise AssertionError(args.command)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
