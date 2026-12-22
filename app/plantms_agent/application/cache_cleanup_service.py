from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .run_lock import RunBusyError, run_operation_lock


_INPUT_FIELDS = {
    "raw_file", "raw_scan_file", "mzml", "mgf", "mdmsp", "dad_chromatogram",
    "dad_pda", "ms_feature_table", "manual_targets", "raw_feature_universe",
    "feature_ms2_link_audit",
}
_CACHE_NAMES = ("checkpoints", "conversion")
_REQUIRED_OUTPUTS = {
    "pipeline_manifest_json", "master_evidence_csv", "paper_table_csv", "paper_table_png",
    "supplementary_review_csv", "review_priority_queue_csv", "review_priority_summary_json",
    "count_ladder_csv",
}


class _UnsafeCache(ValueError):
    pass


@dataclass(frozen=True)
class _File:
    path: Path
    size: int
    mtime_ns: int
    inode: int
    device: int

    @classmethod
    def inspect(cls, path: Path) -> "_File":
        info = path.lstat()
        if _is_reparse(info) or not stat.S_ISREG(info.st_mode):
            raise _UnsafeCache(f"不是普通文件，已保护：{path}")
        return cls(path, info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev)

    def fingerprint(self) -> tuple[str, int, int, int, int]:
        return str(self.path), self.size, self.mtime_ns, self.inode, self.device


def _is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    _File.inspect(path)
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise _UnsafeCache(f"记录格式无效：{path.name}")
    return value


class CacheCleanupService:
    """Clean verified, completed runs' owned conversion/checkpoint caches.

    final_pipeline_v1 is deliberately not a cache: the current result UI still
    reads its summaries, review tables and evidence files. Final packages, source
    inputs, run records, manual decisions and shared libraries are never removed.
    Preview and apply share the worker's per-run operation lock.
    """

    def __init__(self, run_root: Path) -> None:
        # A user-selected root may be a migration junction. Trust that boundary,
        # not links created underneath it, and pin its physical identity.
        self.configured_root = Path(os.path.abspath(run_root))
        self.run_root = self.configured_root.resolve()
        info = self.run_root.stat() if self.run_root.exists() else None
        self._root_identity = (info.st_dev, info.st_ino) if info else None

    def _check_root(self) -> None:
        if self.run_root == Path(self.run_root.anchor):
            raise _UnsafeCache("运行根目录不能是磁盘根目录")
        if self.configured_root.resolve(strict=True) != self.run_root:
            raise _UnsafeCache("运行目录链接目标已变化，请重新扫描")
        info = self.run_root.lstat()
        if _is_reparse(info) or not stat.S_ISDIR(info.st_mode) or (
            info.st_dev, info.st_ino
        ) != self._root_identity:
            raise _UnsafeCache("运行目录身份已变化，请重新扫描")

    def storage_summary(self) -> dict[str, Any]:
        """Read-only logical sizes, never follows child links or deletes files.

        Cache bytes are an inventory, not a promise that every task is eligible
        for deletion. Eligibility is always checked separately by preview/apply.
        """
        result: dict[str, Any] = {
            "root": str(self.run_root), "bytes": 0, "cache_bytes": 0,
            "retained_bytes": 0, "files": 0, "skipped_links": 0,
            "errors": [], "status": "complete",
        }
        try:
            self._check_root()
            pending = [self.run_root]
            while pending:
                directory = pending.pop()
                self._safe_path(directory)
                for entry in directory.iterdir():
                    try:
                        info = entry.lstat()
                        if _is_reparse(info):
                            result["skipped_links"] += 1
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            pending.append(entry)
                        elif stat.S_ISREG(info.st_mode):
                            parts = entry.relative_to(self.run_root).parts
                            cache = len(parts) >= 4 and parts[1] == "analysis" and parts[2] in _CACHE_NAMES
                            result["bytes"] += info.st_size
                            result["cache_bytes" if cache else "retained_bytes"] += info.st_size
                            result["files"] += 1
                    except OSError as exc:
                        result["errors"].append(str(exc))
            self._check_root()
        except (OSError, ValueError) as exc:
            result["errors"].append(str(exc))
        if result["errors"]:
            result["status"] = "partial"
        return result

    def preview(self, run_id: str) -> dict[str, Any]:
        try:
            run_dir = self._run_dir(run_id)
            with run_operation_lock(self.run_root), run_operation_lock(run_dir):
                plan, _files, _folders = self._inspect(run_id)
                return plan
        except RunBusyError:
            return self._empty(run_id, "任务正在执行或清理，暂不能清理缓存。")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return self._empty(run_id, f"已保护此任务：{exc}")

    def apply(self, plan: dict[str, Any]) -> dict[str, Any]:
        run_id = str(plan.get("run_id") or "")
        result: dict[str, Any] = {
            "run_id": run_id, "status": "blocked", "removed_files": 0,
            "removed_bytes": 0, "errors": [], "summary": "未清理任何文件。",
        }
        try:
            run_dir = self._run_dir(run_id)
            with run_operation_lock(self.run_root), run_operation_lock(run_dir):
                fresh, files, folders = self._inspect(run_id)
                if not fresh["eligible"]:
                    result["summary"] = fresh["reason"]
                    return result
                if not plan.get("eligible") or fresh["signature"] != plan.get("signature"):
                    result["summary"] = "任务、缓存或保护范围已变化，请重新扫描后清理。"
                    return result
                for item in files:
                    try:
                        self._safe_path(item.path)
                        if _File.inspect(item.path) != item:
                            raise _UnsafeCache("文件在扫描后发生变化，已跳过")
                        item.path.unlink()
                        result["removed_files"] += 1
                        result["removed_bytes"] += item.size
                    except (OSError, ValueError) as exc:
                        result["errors"].append({"path": str(item.path), "error": str(exc)})
                for folder in sorted(folders, key=lambda value: len(value.parts), reverse=True):
                    try:
                        self._safe_path(folder)
                        # A locked or changed file can leave its parent nonempty.
                        if not any(folder.iterdir()):
                            folder.rmdir()
                        elif not any(_within(Path(item["path"]), folder) for item in result["errors"]):
                            result["errors"].append({
                                "path": str(folder), "error": "目录出现未清理内容，请重新扫描。",
                            })
                    except OSError as exc:
                        result["errors"].append({"path": str(folder), "error": str(exc)})
                    except ValueError as exc:
                        result["errors"].append({"path": str(folder), "error": str(exc)})
                if result["errors"]:
                    result["status"] = "partial" if result["removed_files"] else "failed"
                    result["summary"] = (
                        f"已清理 {result['removed_files']} 个缓存文件；"
                        f"{len(result['errors'])} 项未能清理，请查看原因后重新扫描。"
                    )
                else:
                    result["status"] = "complete"
                    result["summary"] = f"已清理 {result['removed_files']} 个缓存文件，最终结果和源文件已保留。"
                return result
        except RunBusyError:
            result["summary"] = "任务正在执行或清理，未清理文件。"
        except (OSError, ValueError, TypeError, KeyError) as exc:
            result["errors"].append({"path": run_id, "error": str(exc)})
            result["summary"] = f"安全检查未通过，未清理文件：{exc}"
        return result

    @staticmethod
    def _empty(run_id: str, reason: str) -> dict[str, Any]:
        return {
            "run_id": run_id, "eligible": False, "reason": reason,
            "directories": [], "file_count": 0, "bytes": 0, "signature": "",
            "skipped_directories": [],
            "missing_source_files": [],
        }

    def _run_dir(self, run_id: str) -> Path:
        if not isinstance(run_id, str) or not run_id or run_id in {".", ".."} or any(
            char in run_id for char in "/\\:"
        ):
            raise _UnsafeCache("任务标识无效")
        if self.run_root == Path(self.run_root.anchor):
            raise _UnsafeCache("运行根目录不能是磁盘根目录")
        run_dir = self.run_root / run_id
        self._safe_path(run_dir)
        if not run_dir.is_dir():
            raise _UnsafeCache("任务目录不存在")
        return run_dir

    def _safe_path(self, path: Path) -> Path:
        self._check_root()
        path = Path(os.path.abspath(path))
        if _within(path, self.configured_root):
            path = self.run_root / path.relative_to(self.configured_root)
        if not _within(path, self.run_root):
            raise _UnsafeCache(f"路径不属于运行目录：{path}")
        # Check each existing component, not just resolve(), to reject junctions
        # even when they point to another location inside the run root.
        for part in reversed((path, *path.parents)):
            if not _within(part, self.run_root):
                continue
            if _is_reparse(part.lstat()):
                raise _UnsafeCache(f"路径含链接或重解析点：{part}")
        if not _within(path.resolve(), self.run_root):
            raise _UnsafeCache(f"路径解析后越界：{path}")
        return path

    def _inspect(self, run_id: str) -> tuple[dict[str, Any], list[_File], list[Path]]:
        plan = self._empty(run_id, "没有可清理的缓存。")
        run_dir = self._run_dir(run_id)
        record_path = run_dir / "plantms_agent_run.json"
        record = _read_json(record_path)
        if record.get("run_id") != run_id:
            raise _UnsafeCache("任务记录与目录不一致")
        request = record.get("request")
        if not isinstance(request, dict):
            raise _UnsafeCache("任务输入记录缺失")
        if record.get("status") != "complete" or request.get("run_mode") != "final_pipeline":
            plan["reason"] = "仅能清理已完成完整分析的任务；运行、待确认、失败及入口检查任务均保留。"
            return plan, [], []
        if record.get("blockers", []) != []:
            raise _UnsafeCache("任务记录仍有阻断项")
        analysis = Path(str(request.get("analysis_dir") or ""))
        if not analysis.is_absolute():
            raise _UnsafeCache("分析目录必须为绝对路径")
        analysis = self._safe_path(analysis)
        if analysis == run_dir or not _within(analysis, run_dir):
            raise _UnsafeCache("分析目录不是此任务独占的子目录")
        final_hashes = self._verify_final_package(analysis)
        retained_cache = self._retained_cache_dependencies(analysis)
        protections, ledger = self._protected_inputs(run_id, record, run_dir)
        plan["missing_source_files"] = sorted({str(source) for source, reason in protections
            if reason in {"目录包含最初输入的源文件", "目录包含原始源文件",
                          "历史任务缺少初始输入清单，已保守保护当前输入文件"}
            and not source.is_file()})
        files: list[_File] = []
        folders: list[Path] = []
        for name in _CACHE_NAMES:
            candidate = analysis / name
            if not candidate.exists() and not candidate.is_symlink():
                continue
            self._safe_path(candidate)
            if not candidate.is_dir():
                raise _UnsafeCache(f"缓存路径不是目录：{candidate}")
            conflict = next((reason for source, reason in protections if (
                _within(source, candidate) or (source.is_dir() and _within(candidate, source))
            )), "")
            if conflict:
                plan["skipped_directories"].append({"path": str(candidate), "reason": conflict})
                continue
            found_files, found_folders = self._inventory(candidate)
            # Conversion provenance is small and is still shown by the UI.
            # Keep it beside the remaining MS2 instead of breaking its paths.
            retained_cache.update(item.path for item in found_files if
                item.path.suffix.lower() in {".json", ".log"}
                or "conversion_logs" in item.path.relative_to(candidate).parts)
            retained_here = {path for path in retained_cache if _within(path, candidate)}
            found_files = [item for item in found_files if item.path not in retained_here]
            found_folders = [folder for folder in found_folders
                             if not any(_within(path, folder) for path in retained_here)]
            for path in sorted(retained_here):
                plan["skipped_directories"].append({"path": str(path), "reason": "保留二级谱／链接证据或转换审计记录"})
            files.extend(found_files)
            folders.extend(found_folders)
            plan["directories"].append({
                "path": str(candidate), "files": len(found_files),
                "bytes": sum(item.size for item in found_files),
            })
        plan["file_count"] = len(files)
        plan["bytes"] = sum(item.size for item in files)
        plan["eligible"] = bool(files or folders)
        if plan["eligible"]:
            plan["reason"] = "可清理已完成任务的检查点和转换缓存，最终结果与源文件保留。"
            if plan["skipped_directories"]:
                plan["reason"] += "源文件、跨任务引用、重新匹配证据及审计记录已排除。"
        elif plan["skipped_directories"]:
            plan["reason"] = "剩余文件属于源文件、跨任务引用或保留证据，无可清理内容。"
        signature_data = {
            "root": str(self.run_root), "root_identity": self._root_identity,
            "run_id": run_id, "record": _digest(record_path),
            "finals": final_hashes, "ledger": ledger, "directories": plan["directories"],
            "retained_cache": [(str(path), _digest(path)) for path in sorted(retained_cache)],
            "skipped": plan["skipped_directories"],
            "missing_sources": plan["missing_source_files"],
            "files": [item.fingerprint() for item in files],
            "folders": [str(folder) for folder in folders],
        }
        plan["signature"] = hashlib.sha256(json.dumps(
            signature_data, sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        return plan, files, folders

    def _retained_cache_dependencies(self, analysis: Path) -> set[Path]:
        manifest = _read_json(analysis / "final_outputs" / "final_pipeline_manifest.json")
        retained: set[Path] = set()
        if manifest.get("analysis_profile") != "group_ms_match":
            return retained
        inputs = manifest.get("inputs")
        if not isinstance(inputs, dict):
            raise _UnsafeCache("缺少重新匹配输入清单，无法安全清理")
        for field in ("mgf", "feature_ms2_link_audit"):
            value = inputs.get(field)
            if not isinstance(value, dict):
                raise _UnsafeCache(f"缺少重新匹配输入：{field}")
            raw = Path(str(value.get("path") or ""))
            if not raw.is_absolute():
                raise _UnsafeCache(f"重新匹配输入路径无效：{field}")
            absolute = Path(os.path.abspath(raw))
            if _within(absolute, self.configured_root):
                absolute = self.run_root / absolute.relative_to(self.configured_root)
            if not any(_within(absolute, analysis / name) for name in _CACHE_NAMES):
                continue
            path = self._safe_path(raw)
            if _File.inspect(path).size <= 0 or _digest(path) != value.get("sha256"):
                raise _UnsafeCache(f"重新匹配证据缺失或内容变化，已保护缓存：{field}")
            retained.add(path)
        return retained

    def _verify_final_package(self, analysis: Path) -> list[tuple[str, str]]:
        final_dir = self._safe_path(analysis / "final_outputs")
        index_path = self._safe_path(final_dir / "final_output_index.json")
        index = _read_json(index_path)
        if index.get("status") != "complete_final_output_package":
            raise _UnsafeCache("最终结果包未完成")
        group_screening = index.get("analysis_profile") == "group_ms_match"
        entries = index.get("files")
        if not isinstance(entries, list) or not entries:
            raise _UnsafeCache("最终结果索引没有文件")
        seen: set[str] = set()
        seen_targets: set[Path] = set()
        hashes: list[tuple[str, str]] = [(str(index_path), _digest(index_path))]
        for entry in entries:
            if not isinstance(entry, dict):
                raise _UnsafeCache("最终结果索引条目无效")
            key = str(entry.get("key") or "")
            if not key or key in seen:
                raise _UnsafeCache("最终结果索引键缺失或重复")
            seen.add(key)
            target = Path(str(entry.get("file") or ""))
            source = Path(str(entry.get("source") or ""))
            if not target.is_absolute() or not source.is_absolute():
                raise _UnsafeCache("最终结果索引路径无效")
            target = self._safe_path(target)
            source = self._safe_path(source)
            if target in seen_targets:
                raise _UnsafeCache("最终结果索引重复引用同一文件")
            seen_targets.add(target)
            if target.parent != final_dir or not _within(source, analysis) or _within(source, final_dir):
                raise _UnsafeCache("最终结果索引路径越界")
            if any(_within(source, analysis / name) for name in _CACHE_NAMES):
                raise _UnsafeCache("最终结果仍直接依赖待清理缓存")
            if _File.inspect(target).size <= 0 or _File.inspect(source).size <= 0:
                raise _UnsafeCache("最终结果文件为空")
            digest = _digest(target)
            if "sha256" in entry and entry["sha256"] != digest:
                raise _UnsafeCache(f"最终结果校验值不匹配：{target.name}")
            if "bytes" in entry and entry["bytes"] != target.stat().st_size:
                raise _UnsafeCache(f"最终结果大小不匹配：{target.name}")
            if digest != _digest(source):
                raise _UnsafeCache(f"最终结果与原产物不一致：{target.name}")
            hashes.append((str(target), digest))
            if key == "pipeline_manifest_json":
                if target.name != "final_pipeline_manifest.json":
                    raise _UnsafeCache("最终流程清单文件名异常")
                manifest = _read_json(target)
                complete = (manifest.get("status") == "complete_group_ms_screening" and manifest.get("analysis_profile") == "group_ms_match" and manifest.get("group_screening_complete") is True and manifest.get("final_reporting_allowed") is False and manifest.get("exact_identity_confirmed") is False) if group_screening else (manifest.get("status") == "complete_postflight_verified" and manifest.get("final_reporting_allowed") is True)
                if not complete or any(
                    manifest.get(field) != [] for field in ("landing_blockers", "postflight_blockers")
                ):
                    raise _UnsafeCache("最终流程未通过完整校验或仍存在阻断")
        required_outputs = {"pipeline_manifest_json", "master_evidence_csv", "group_ms_matches_csv", "review_priority_queue_csv", "unmatched_or_unusable_features_csv"} if group_screening else _REQUIRED_OUTPUTS
        if not required_outputs.issubset(seen):
            raise _UnsafeCache("最终结果包缺少必要的结果表、表格图片或流程清单")
        return hashes

    def _protected_inputs(
        self, run_id: str, record: dict[str, Any], run_dir: Path,
    ) -> tuple[list[tuple[Path, str]], list[tuple[str, str]]]:
        protected: list[tuple[Path, str]] = []
        ledger: list[tuple[str, str]] = []

        def protect(value: Any, reason: str) -> None:
            if value is None:
                return
            if not isinstance(value, str):
                raise _UnsafeCache("输入文件路径类型无效，无法确认归属")
            if not value.strip():
                return
            path = Path(value)
            if not path.is_absolute():
                raise _UnsafeCache("输入文件路径不是绝对路径，无法确认归属")
            protected.append((Path(os.path.abspath(path)), reason))
            protected.append((path.resolve(), reason))

        request = record["request"]
        artifacts = record.get("artifacts") or {}
        if not isinstance(artifacts, dict):
            raise _UnsafeCache("任务产物记录无效")
        source_manifest = artifacts.get("source_input_manifest")
        if source_manifest:
            path = self._safe_path(Path(str(source_manifest)))
            if path != run_dir / "source_inputs.json":
                raise _UnsafeCache("初始输入清单位置无效")
            snapshot = _read_json(path)
            inputs = snapshot.get("inputs")
            if not isinstance(inputs, dict):
                raise _UnsafeCache("初始输入清单无效")
            for value in inputs.values():
                protect(value, "目录包含最初输入的源文件")
            ledger.append((str(path), _digest(path)))
        else:
            for field in _INPUT_FIELDS:
                protect(request.get(field), "历史任务缺少初始输入清单，已保守保护当前输入文件")
        for field in ("raw_file", "raw_scan_file"):
            protect(request.get(field), "目录包含原始源文件")
        for folder in sorted(self.run_root.iterdir(), key=lambda item: item.name):
            if not folder.is_dir() or folder == run_dir:
                continue
            path = folder / "plantms_agent_run.json"
            if not path.exists():
                continue
            self._safe_path(path)
            other = _read_json(path)
            ledger.append((str(path), _digest(path)))
            other_request = other.get("request")
            if not isinstance(other_request, dict):
                raise _UnsafeCache(f"无法核验其他任务引用：{folder.name}")
            reason = f"目录被其他任务引用：{folder.name}"
            for field in _INPUT_FIELDS | {"analysis_dir"}:
                protect(other_request.get(field), reason)
            other_artifacts = other.get("artifacts") or {}
            if not isinstance(other_artifacts, dict):
                raise _UnsafeCache(f"无法核验其他任务产物引用：{folder.name}")
            for value in other_artifacts.values():
                if isinstance(value, str) and Path(value).is_absolute():
                    protect(value, reason)
            manifest_value = other_artifacts.get("source_input_manifest")
            if manifest_value:
                manifest_path = self._safe_path(Path(str(manifest_value)))
                snapshot = _read_json(manifest_path)
                if not isinstance(snapshot.get("inputs"), dict):
                    raise _UnsafeCache(f"无法核验其他任务的初始输入：{folder.name}")
                ledger.append((str(manifest_path), _digest(manifest_path)))
                for value in snapshot["inputs"].values():
                    protect(value, reason)
        return protected, ledger

    def _inventory(self, directory: Path) -> tuple[list[_File], list[Path]]:
        files: list[_File] = []
        folders: list[Path] = []
        pending = [directory]
        while pending:
            current = pending.pop()
            self._safe_path(current)
            folders.append(current)
            for entry in sorted(current.iterdir(), key=lambda item: item.name):
                info = entry.lstat()
                if _is_reparse(info):
                    raise _UnsafeCache(f"缓存含链接或重解析点，已保护：{entry}")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry)
                else:
                    files.append(_File.inspect(entry))
        return files, folders
