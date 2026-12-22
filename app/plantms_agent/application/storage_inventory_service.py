"""User-facing, metadata-only storage inventory. No deletion API by design."""
from __future__ import annotations

import os
import shutil
import stat
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cache_cleanup_service import _is_reparse
from .windows_storage import allocation_snapshot_reader


POLICIES = {
    "archives": ("旧版本、回滚与审计归档", "登记目录；先查引用再清理，不按目录名删除"),
    "program": ("程序与运行依赖", "随版本更新；不由缓存清理删除"),
    "knowledge": ("文献与 MS 证据库", "保留原文与来源；仅无损整理副本"),
    "results": ("分析结果与保留文件", "保留结果、谱图核对证据及人工判定"),
    "cache": ("转换／检查点文件", "待逐任务核验；不等于可删除容量"),
    "settings": ("配置、日志与诊断", "保留配置；诊断导出不含凭据"),
    "tools": ("外部分析工具", "独立组件；不由缓存清理删除"),
}


@dataclass(frozen=True)
class StorageRoot:
    kind: str
    path: Path


class StorageInventoryService:
    def __init__(self, roots: list[StorageRoot]) -> None:
        if any(root.kind not in {"program", "knowledge", "results", "settings", "tools", "archives"} for root in roots):
            raise ValueError("unknown storage root category")
        self.roots = roots
        self.cancelled = threading.Event()
        self._progress: dict[str, Any] = {"files": 0, "category": ""}

    def cancel(self) -> None:
        self.cancelled.set()

    def progress(self) -> dict[str, Any]:
        return dict(self._progress)

    def scan(self) -> dict[str, Any]:
        buckets = {key: dict(key=key,label=value[0],policy=value[1],allocated_bytes=0,
            logical_bytes=0,files=0,paths=[]) for key,value in POLICIES.items()}
        result: dict[str, Any] = dict(schema_version=1,status="complete",rows=[],errors=[],
            skipped_links=0,duplicate_files=0,missing_roots=[],volumes=[],
            measured_at_utc=datetime.now(timezone.utc).isoformat(),files=0,
            allocated_bytes=0,logical_bytes=0,cleanup_authorized=False,
            scope="configured_runtime_roots_only",original_samples_outside_scope=True)
        seen: set[tuple[int,int]] = set()
        resolved: set[Path] = set()
        volumes: set[str] = set()
        allocation = allocation_snapshot_reader()
        for spec in self.roots:
            if self.cancelled.is_set():
                break
            try:
                root = spec.path.resolve(strict=True)
                if not root.is_dir() or root == Path(root.anchor):
                    raise ValueError("storage root must be a specific directory")
                root_stat = root.stat()
            except FileNotFoundError:
                result["missing_roots"].append(spec.kind)
                continue
            except (OSError,ValueError) as exc:
                result["errors"].append(dict(category=spec.kind,error_type=type(exc).__name__))
                continue
            if root in resolved:
                continue
            resolved.add(root)
            buckets[spec.kind]["paths"].append(str(root))
            if spec.kind == "results":
                buckets["cache"]["paths"].append(str(root))
            anchor = root.anchor
            if anchor not in volumes:
                try:
                    disk = shutil.disk_usage(root)
                    result["volumes"].append(dict(volume=anchor,free_bytes=disk.free,total_bytes=disk.total))
                    volumes.add(anchor)
                except OSError as exc:
                    result["errors"].append(dict(category=spec.kind,error_type=type(exc).__name__))
            self._progress = dict(files=result["files"],category=POLICIES[spec.kind][0])
            pending = [root]
            while pending and not self.cancelled.is_set():
                directory = pending.pop()
                try:
                    # Do not descend into links introduced since enumeration.
                    if directory != root and _is_reparse(directory.lstat()):
                        result["skipped_links"] += 1
                        continue
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            if self.cancelled.is_set():
                                break
                            try:
                                info = entry.stat(follow_symlinks=False)
                                if _is_reparse(info):
                                    result["skipped_links"] += 1
                                    continue
                                if stat.S_ISDIR(info.st_mode):
                                    pending.append(Path(entry.path))
                                    continue
                                if not stat.S_ISREG(info.st_mode):
                                    continue
                                # Windows DirEntry.stat can omit inode numbers.
                                info = os.stat(entry.path,follow_symlinks=False)
                                identity = (info.st_dev,info.st_ino)
                                if not info.st_ino:
                                    raise OSError("file identity unavailable")
                                if identity in seen:
                                    result["duplicate_files"] += 1
                                    continue
                                path = Path(entry.path)
                                allocated = allocation(path)
                                seen.add(identity)
                                key = spec.kind
                                parts = path.relative_to(root).parts
                                if key == "results" and len(parts)>=4 and parts[1]=="analysis" and parts[2] in {"conversion","checkpoints"}:
                                    key = "cache"
                                bucket = buckets[key]
                                bucket["allocated_bytes"] += allocated
                                bucket["logical_bytes"] += info.st_size
                                bucket["files"] += 1
                                result["files"] += 1
                                self._progress = dict(files=result["files"],category=POLICIES[spec.kind][0])
                            except (OSError,ValueError) as exc:
                                result["errors"].append(dict(category=spec.kind,error_type=type(exc).__name__))
                except (OSError,ValueError) as exc:
                    result["errors"].append(dict(category=spec.kind,error_type=type(exc).__name__))
            try:
                after = root.stat()
                if spec.path.resolve(strict=True)!=root or (after.st_dev,after.st_ino)!=(root_stat.st_dev,root_stat.st_ino):
                    raise ValueError("root changed during scan")
            except (OSError,ValueError) as exc:
                result["errors"].append(dict(category=spec.kind,error_type=type(exc).__name__))
        result["rows"] = list(buckets.values())
        result["allocated_bytes"] = sum(row["allocated_bytes"] for row in result["rows"])
        result["logical_bytes"] = sum(row["logical_bytes"] for row in result["rows"])
        if self.cancelled.is_set():
            result["status"] = "cancelled"
        elif result["errors"] or result["missing_roots"] or result["skipped_links"]:
            result["status"] = "partial"
        return result


def public_storage_report(result: dict[str, Any]) -> dict[str, Any]:
    """Allowlist export: no local paths, filenames, config fields or credentials."""
    return dict(schema_version=1,measured_at_utc=result.get("measured_at_utc"),
        status=result.get("status"),scope=result.get("scope"),
        allocated_bytes=result.get("allocated_bytes"),logical_bytes=result.get("logical_bytes"),
        files=result.get("files"),skipped_links=result.get("skipped_links"),
        duplicate_files=result.get("duplicate_files"),cleanup_authorized=False,
        missing_roots=list(result.get("missing_roots",[])),error_count=len(result.get("errors",[])),
        rows=[{key:row.get(key) for key in ("key","label","policy","allocated_bytes","logical_bytes","files")}
              for row in result.get("rows",[])],
        volumes=[dict(label=f"磁盘 {index+1}",free_bytes=row["free_bytes"],total_bytes=row["total_bytes"])
                 for index,row in enumerate(result.get("volumes",[]))])
