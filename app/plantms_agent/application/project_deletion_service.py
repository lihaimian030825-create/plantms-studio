"""Explicit, preview-bound deletion of one owned analysis, never source data."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from contextlib import ExitStack
from pathlib import Path

from .cache_cleanup_service import CacheCleanupService, _File, _is_reparse, _within
from .run_lock import run_operation_lock


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


class ProjectDeletionService:
    def __init__(self, run_root, *, protected_paths=()):
        self.guard = CacheCleanupService(Path(run_root))
        self.root = self.guard.run_root
        self.protected_paths = [Path(path).resolve() for path in protected_paths if path]

    def _leases(self, stack, run_id):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', run_id):
            raise ValueError('任务标识不安全')
        self.guard._check_root()
        target = self.guard._run_dir(run_id)
        if target.resolve().parent != self.root or target.resolve() == self.root:
            raise ValueError('只能删除运行根目录的单个直属项目')
        stack.enter_context(run_operation_lock(self.root))
        # Freeze sibling registrations and references while checking/deleting.
        for directory in sorted(self.root.iterdir()):
            if directory.is_dir() and (directory / 'plantms_agent_run.json').exists():
                self.guard._safe_path(directory)
                stack.enter_context(run_operation_lock(directory))
        return target

    def _inspect(self, run_id, target):
        if any(_within(path, target) for path in self.protected_paths):
            raise ValueError('项目目录内含正式库、配置或运行组件，已保护，不能整项删除')
        state = json.loads((target / 'plantms_agent_run.json').read_text(encoding='utf-8'))
        if state.get('run_id') != run_id or state.get('status') in {'created', 'running'}:
            raise ValueError('任务正在启动或运行，或记录与目录不一致；不能删除')
        request = state.get('request') or {}
        analysis = Path(request.get('analysis_dir') or target / 'analysis').resolve()
        if not _within(analysis, target):
            raise ValueError('分析结果位于项目目录之外；不能承诺完整删除，已保护。请先处理外部结果目录。')
        protected = []
        source_manifest = target / 'source_inputs.json'
        if source_manifest.exists():
            protected += list(_strings(json.loads(source_manifest.read_text(encoding='utf-8'))))
        protected += [request.get(k, '') for k in ('raw_file', 'raw_scan_file')]
        for text in protected:
            if text and Path(text).is_absolute() and _within(Path(text).resolve(), target):
                raise ValueError('用户源文件位于本项目目录内，删除会伤及源文件；已保护')
        for path in self.root.glob('*/plantms_agent_run.json'):
            if path.parent == target:
                continue
            other = json.loads(path.read_text(encoding='utf-8'))
            for text in _strings(other):
                try:
                    candidate = Path(text)
                    if candidate.is_absolute() and _within(candidate.resolve(), target):
                        raise ValueError(f'其他项目 {path.parent.name} 正在引用此分析；不能删除共享证据')
                except (OSError, RuntimeError):
                    continue
            manifest = path.parent / 'source_inputs.json'
            if manifest.exists():
                for text in _strings(json.loads(manifest.read_text(encoding='utf-8'))):
                    if text and Path(text).is_absolute() and _within(Path(text).resolve(), target):
                        raise ValueError(f'其他项目 {path.parent.name} 将此分析文件作为输入；不能删除')
        files, folders, pending = [], [], [target]
        while pending:
            directory = pending.pop()
            self.guard._safe_path(directory)
            for path in directory.iterdir():
                info = path.lstat()
                if _is_reparse(info):
                    raise ValueError('项目包含链接或目录联接，未进入删除计划')
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    folders.append(path)
                elif stat.S_ISREG(info.st_mode):
                    if path.name not in {'.operation.lock', '.plantms-deleting.json'}:
                        files.append(_File.inspect(path))
                else:
                    raise ValueError('项目包含非普通文件，已保护')
        fingerprint = hashlib.sha256(json.dumps(sorted(item.fingerprint() for item in files)).encode()).hexdigest()
        return dict(run_id=run_id, eligible=True, path=str(target), bytes=sum(item.size for item in files),
                    file_count=len(files), signature=fingerprint,
                    source_files_preserved=True, external_exports_preserved=True), files, folders

    def preview(self, run_id):
        try:
            with ExitStack() as stack:
                target = self._leases(stack, run_id)
                plan, _, _ = self._inspect(run_id, target)
                return plan
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            return dict(run_id=run_id, eligible=False, reason=str(exc))

    def apply(self, plan):
        result = dict(run_id=plan.get('run_id'), status='blocked', removed_files=0, removed_bytes=0, errors=[])
        try:
            with ExitStack() as stack:
                run_id = str(plan.get('run_id') or '')
                target = self._leases(stack, run_id)
                fresh, files, folders = self._inspect(run_id, target)
                if not plan.get('eligible') or fresh['signature'] != plan.get('signature'):
                    raise ValueError('文件或任务状态在预览后发生变化，请重新预览')
                marker = target / '.plantms-deleting.json'
                marker.write_text(json.dumps(dict(run_id=run_id, started_at=time.time())), encoding='utf-8')
                # Keep recovery metadata until all bulk data is removed.
                metadata = {'plantms_agent_run.json', 'source_inputs.json', '.plantms-archived.json'}
                ordered = [item for item in files if item.path.name not in metadata]
                for item in ordered:
                    try:
                        self.guard._safe_path(item.path)
                        if _File.inspect(item.path) != item:
                            raise ValueError('文件已变化，停止删除')
                        item.path.unlink()
                        result['removed_files'] += 1
                        result['removed_bytes'] += item.size
                    except (OSError, ValueError) as exc:
                        result['errors'].append(dict(path=str(item.path), reason=str(exc)))
                        break
                if result['errors']:
                    result['status'] = 'partial'
                else:
                    # Child leases are not used by the run engine, but release
                    # these empty lock files before removing their directories.
                    for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
                        for lock in folder.glob('.operation.lock'):
                            lock.unlink()
                        folder.rmdir()
                    # State stays readable if bulk deletion or directory removal fails.
                    for item in sorted((item for item in files if item.path.name in metadata),
                                       key=lambda item: item.path.name == 'plantms_agent_run.json'):
                        self.guard._safe_path(item.path)
                        if _File.inspect(item.path) != item:
                            raise ValueError('恢复记录已变化，停止删除')
                        item.path.unlink()
                        result['removed_files'] += 1
                        result['removed_bytes'] += item.size
                    marker.unlink()
                    result['status'] = 'complete'
            if result['status'] == 'complete':
                # Windows cannot unlink the target lease until its handle closes.
                # State is already absent, so a stale caller cannot execute it.
                self.guard._safe_path(target)
                (target / '.operation.lock').unlink(missing_ok=True)
                target.rmdir()
            receipts = self.root.parent / 'deletion_receipts'
            receipts.mkdir(exist_ok=True)
            receipt = receipts / f"{result['run_id']}_{time.time_ns()}.json"
            receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            result['status'] = 'partial' if result['removed_files'] else 'blocked'
            result['errors'].append(dict(reason=str(exc)))
        return result
