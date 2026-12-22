from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from .cache_cleanup_service import _is_reparse, _within
from .windows_storage import allocated, allocated_stream, compress_verified, digest_stream, locked_file, replace_document_alias


TEXT = {".html", ".htm", ".xml", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".log", ".mgf", ".msp"}
DOCUMENTS = {".pdf", ".zip", ".xlsx", ".docx", ".pptx"}
MANAGED_DOWNLOADS = {"cloud_attachments", "cloud_zip_members", "cloud_zip_packages", "attachment_archives"}


class LiteratureStorageService:
    """Preserve names and bytes: compress text, share immutable duplicate documents.

    No source path is deleted. Hard-linked evidence is made read-only to avoid
    accidentally editing every alias. Mutable extraction tables never share links.
    Original sample files, SQLite databases and external user files are excluded.
    """
    def __init__(self, knowledge_root: Path) -> None:
        self.alias = Path(os.path.abspath(knowledge_root))
        self.root = self.alias.resolve(strict=True)
        value = self.root.stat()
        self.identity = (value.st_dev, value.st_ino)
        self._progress: dict[str, Any] = {"phase":"idle","done":0,"total":0,"saved_bytes":0}
        self._mutex = threading.Lock()
        self._created_links: dict[tuple[int,int],int] = {}

    def progress(self) -> dict[str, Any]:
        with self._mutex:
            return dict(self._progress)

    def _update(self, **values: Any) -> None:
        with self._mutex:
            self._progress.update(values)

    def _safe(self, path: Path) -> Path:
        if self.alias.resolve(strict=True) != self.root:
            raise ValueError("文献根目录目标变化，停止整理")
        value = self.root.lstat()
        if _is_reparse(value) or (value.st_dev,value.st_ino) != self.identity:
            raise ValueError("文献根目录身份变化，停止整理")
        path = Path(os.path.abspath(path))
        if not _within(path,self.root):
            raise ValueError("路径超出文献目录")
        for parent in (path,*path.parents):
            if _within(parent,self.root) and _is_reparse(parent.lstat()):
                raise ValueError("文献目录内有链接或重解析点，停止整理")
        return path

    def _document_scope(self, path: Path) -> bool:
        parts = path.relative_to(self.root).parts
        return bool(parts and (parts[0] == "fulltext_repository" or (
            len(parts) >= 4 and parts[0].startswith("berry_") and parts[1] == "itemwise_extraction"
            and parts[2] in MANAGED_DOWNLOADS)))

    @staticmethod
    def _fingerprint(path: Path) -> tuple[int,int,int,int]:
        value = path.stat()
        return value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns

    def preview(self) -> dict[str, Any]:
        self._update(phase="scan",done=0,total=0,saved_bytes=0)
        text, size_groups = [], defaultdict(list)
        pending = [self.root]
        seen = set()
        skipped_links = 0
        while pending:
            directory = self._safe(pending.pop())
            for path in directory.iterdir():
                value = path.lstat()
                if _is_reparse(value):
                    skipped_links += 1
                    continue
                if stat.S_ISDIR(value.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(value.st_mode) and value.st_size >= 65536:
                    identity = (value.st_dev,value.st_ino)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    suffix = path.suffix.lower()
                    if suffix in TEXT and not (getattr(value,"st_file_attributes",0) & (0x800|0x4000)):
                        text.append(dict(path=str(path),fingerprint=self._fingerprint(path),bytes=value.st_size))
                    elif suffix in DOCUMENTS and self._document_scope(path) and value.st_nlink == 1:
                        size_groups[(value.st_dev,value.st_size,suffix)].append(path)
        groups = []
        for paths in size_groups.values():
            if len(paths) < 2:
                continue
            hashes = defaultdict(list)
            for path in paths:
                self._safe(path)
                with locked_file(path) as handle:
                    fingerprint = os.fstat(handle.fileno())
                    hashes[digest_stream(handle)].append(dict(path=str(path), fingerprint=(fingerprint.st_dev,
                        fingerprint.st_ino,fingerprint.st_size,fingerprint.st_mtime_ns), bytes=fingerprint.st_size))
            for digest, entries in hashes.items():
                if len(entries) > 1:
                    groups.append(dict(sha256=digest,files=entries))
        plan = dict(root=str(self.root),root_identity=self.identity,text_files=text,duplicate_groups=groups,
                    text_bytes=sum(item["bytes"] for item in text),
                    duplicate_logical_bytes=sum(sum(item["bytes"] for item in group["files"][1:]) for group in groups),
                    skipped_links=skipped_links)
        plan["signature"] = self._signature(plan)
        self._update(phase="ready",total=len(text)+sum(len(g["files"])-1 for g in groups))
        return plan

    @staticmethod
    def _signature(plan: dict) -> str:
        return hashlib.sha256(json.dumps({k:v for k,v in plan.items() if k != "signature"},
            sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def _validate_item(self, item: dict) -> Path:
        path = self._safe(Path(item["path"]))
        if self._fingerprint(path) != tuple(item["fingerprint"]):
            raise ValueError("文件在预览后变化，已跳过")
        return path

    def _merge(self, keeper: dict, item: dict, digest: str) -> dict:
        source, target = self._validate_item(keeper), self._validate_item(item)
        if not all(path.suffix.lower() in DOCUMENTS and self._document_scope(path) for path in (source,target)):
            raise ValueError("不是受管原文附件，拒绝合并")
        if source.stat().st_dev != target.stat().st_dev or target.stat().st_nlink != 1:
            raise ValueError("不在同一磁盘或副本已被共享，拒绝合并")
        source_info = source.stat()
        source_identity = (source_info.st_dev,source_info.st_ino)
        if source_info.st_nlink != 1 + self._created_links.get(source_identity,0):
            raise ValueError("原文新增了未核验的硬链接，已保护")
        if target.stat().st_mode & stat.S_IWRITE == 0:
            raise ValueError("原副本已有只读保护，保持不动")
        temporary = target.with_name(target.name + ".dedup-" + uuid.uuid4().hex + ".tmp")
        previous_mode = source.stat().st_mode
        committed = False
        with locked_file(source,allow_delete=True) as original, locked_file(target,allow_delete=True) as duplicate:
            for handle, expected in ((original,keeper),(duplicate,item)):
                value = os.fstat(handle.fileno())
                if (value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns) != tuple(expected["fingerprint"]):
                    raise ValueError("打开的文件身份与预览不同")
                if digest_stream(handle) != digest:
                    raise ValueError("原文校验值变化，拒绝合并")
            before = allocated_stream(duplicate)
            self._safe(source)
            self._safe(target)
            # All aliases are immutable evidence, never mutable extraction rows.
            try:
                # Windows cannot rename a read-only source alias. Temporarily
                # allow metadata rename while the shared file object remains
                # locked against every writer, including other hard links.
                source.chmod(source.stat().st_mode | stat.S_IWRITE)
                os.link(source,temporary)
                replace_document_alias(temporary,target)
                committed = True
                self._created_links[source_identity] = self._created_links.get(source_identity,0) + 1
            finally:
                try:
                    if temporary.exists():
                        temporary.chmod(temporary.stat().st_mode | stat.S_IWRITE)
                        temporary.unlink()
                finally:
                    source.chmod(previous_mode & ~stat.S_IWRITE if committed else previous_mode)
        with locked_file(target) as handle:
            if digest_stream(handle) != digest or not os.path.samefile(source,target):
                raise RuntimeError("合并后原文校验失败，停止整理")
        return dict(path=str(target),keeper=str(source),sha256=digest,saved_bytes=before,
                    content_unchanged=True,path_preserved=True,read_only=True)

    def apply(self, plan: dict[str, Any]) -> dict[str, Any]:
        if plan.get("signature") != self._signature(plan) or plan.get("root") != str(self.root) or tuple(plan.get("root_identity",())) != self.identity:
            raise ValueError("整理预览无效，请重新扫描")
        self._safe(self.root)
        result: dict[str, Any] = dict(status="complete",saved_bytes=0,compressed_files=0,merged_files=0,
                                      unchanged_bytes=True,entries=[],errors=[])
        self._update(phase="apply",done=0,saved_bytes=0,
                     total=len(plan["text_files"])+sum(len(group["files"])-1 for group in plan["duplicate_groups"]))
        for group in plan["duplicate_groups"]:
            for item in group["files"][1:]:
                try:
                    entry = self._merge(group["files"][0],item,group["sha256"])
                    result["entries"].append(entry)
                    result["saved_bytes"] += entry["saved_bytes"]
                    result["merged_files"] += 1
                except (OSError,ValueError) as exc:
                    result["errors"].append(dict(path=item["path"],error=str(exc)))
                self._update(done=result["merged_files"]+result["compressed_files"],saved_bytes=result["saved_bytes"])
        for item in plan["text_files"]:
            try:
                path = self._validate_item(item)
                if path.suffix.lower() not in TEXT:
                    raise ValueError("文件不在可压缩文本白名单")
                entry = dict(path=str(path),**compress_verified(path,tuple(item["fingerprint"])))
                result["entries"].append(entry)
                result["saved_bytes"] += entry["saved_bytes"]
                result["compressed_files"] += 1
            except (OSError,ValueError) as exc:
                result["errors"].append(dict(path=item["path"],error=str(exc)))
            self._update(done=result["merged_files"]+result["compressed_files"],saved_bytes=result["saved_bytes"])
        result["status"] = "partial" if result["errors"] else "complete"
        self._update(phase="finished",saved_bytes=result["saved_bytes"])
        return result
