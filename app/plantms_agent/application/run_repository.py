from __future__ import annotations

import json
import os
import stat
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..domain.run_record import RunRecord
from ..domain.sample_request import SampleRequest
from ..domain.workflow_state import RUN_STATES
from .run_lock import RunBusyError, run_operation_lock


class RunRepository:
    """Atomic JSON run-state repository shared by the desktop and worker layers."""

    def __init__(self, run_root: Path) -> None:
        self.run_root = Path(run_root)
        self.run_root.mkdir(parents=True, exist_ok=True)
        self._save_lock = threading.Lock()

    def run_dir(self, run_id: str) -> Path:
        if not isinstance(run_id, str) or not run_id or run_id in {'.', '..'} or any(c in run_id for c in '/\\:'):
            raise ValueError('任务标识无效')
        return self.run_root / run_id

    def _archive_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / '.plantms-archived.json'

    def is_archived(self, run_id: str) -> bool:
        path = self._archive_path(run_id)
        return path.exists() or path.is_symlink()

    def _safe_archive_dir(self, run_id: str) -> Path:
        directory = self.run_dir(run_id)
        root = self.run_root.resolve()
        if root == Path(root.anchor) or directory.resolve().parent != root:
            raise ValueError('项目路径越界')
        for path in (directory, *directory.parents):
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('项目路径包含链接或目录联接，不能移除')
        for path in (self.state_path(run_id), self._archive_path(run_id)):
            if path.exists() or path.is_symlink():
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    raise ValueError('项目记录不是普通文件')
        return directory

    def archive(self, run_id: str) -> None:
        directory = self._safe_archive_dir(run_id)
        with run_operation_lock(self.run_root), run_operation_lock(directory):
            record = self.load(run_id)
            if record.run_id != run_id or record.status in {'running', 'created'}:
                raise ValueError('运行中或正在启动的项目不能移除；请先结束运行')
            marker = self._archive_path(run_id)
            temporary = marker.with_name(marker.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps({'run_id': run_id, 'archived_at': time.time(),
                    'source_and_result_files_preserved': True}, ensure_ascii=False), encoding='utf-8')
                os.replace(temporary, marker)
            finally:
                temporary.unlink(missing_ok=True)

    def restore(self, run_id: str) -> None:
        directory = self._safe_archive_dir(run_id)
        with run_operation_lock(self.run_root), run_operation_lock(directory):
            marker = self._archive_path(run_id)
            data = json.loads(marker.read_text(encoding='utf-8'))
            state = json.loads(self.state_path(run_id).read_text(encoding='utf-8'))
            if data.get('run_id') != run_id or state.get('run_id') != run_id:
                raise ValueError('移除记录与项目不一致，未恢复')
            marker.unlink()

    def state_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "plantms_agent_run.json"

    def load(self, run_id: str, *, include_archived: bool = False) -> RunRecord:
        if self.is_archived(run_id) and not include_archived:
            raise FileNotFoundError('项目已移除，请先从“已移除项目”中恢复')
        # Windows/USB scanners can briefly deny a reader while an atomic state
        # replacement is committed. Bound retries; never spin indefinitely.
        for attempt in range(6):
            try:
                data = json.loads(self.state_path(run_id).read_text(encoding="utf-8"))
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02 * (attempt + 1))
        return RunRecord(
            run_id=data["run_id"], request=SampleRequest.from_dict(data["request"]),
            status=data["status"], created_at=float(data["created_at"]),
            updated_at=float(data["updated_at"]), message=data.get("message", ""),
            commands=data.get("commands", []), artifacts=data.get("artifacts", {}),
            blockers=data.get("blockers", []), events=data.get("events", []),
            app_version=data.get('app_version',''), engine_fingerprint=data.get('engine_fingerprint',''),
        )

    def list(self, *, archived: bool = False) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for path in self.run_root.glob("*/plantms_agent_run.json"):
            try:
                removed = self.is_archived(path.parent.name)
                if removed != archived:
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or data.get('run_id') != path.parent.name:
                    continue
                data['archived'] = removed
                records.append(data)
            except (OSError, ValueError):
                continue
        return sorted(records, key=lambda item: (float(item.get("updated_at", 0) or 0), str(item.get("run_id", ""))), reverse=True)

    def recover_stale(self, *, stale_after_seconds: float = 900.0) -> list[str]:
        """Fail closed when a previous worker disappeared without finalizing a run."""
        cutoff = time.time() - max(60.0, stale_after_seconds)
        recovered: list[str] = []
        for path in self.run_root.glob("*/plantms_agent_run.json"):
            try:
                if self.is_archived(path.parent.name):
                    continue
                # A quiet long-running stage is not a dead worker. Respect the
                # same lease used by execution and cleanup, then reread its state.
                with run_operation_lock(path.parent):
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if data.get("status") not in {"created", "running"}:
                        continue
                    if float(data.get("updated_at", 0) or 0) >= cutoff:
                        continue
                    run_id = str(data.get("run_id") or path.parent.name)
                    if run_id != path.parent.name:
                        continue
                    record = self.load(run_id)
                    if "interrupted_stale_worker" not in record.blockers:
                        record.blockers.append("interrupted_stale_worker")
                    record.artifacts["recovery_previous_status"] = record.status
                    record.artifacts["recovery_detected_at"] = str(time.time())
                    self.append_event(
                        record,
                        "recovery",
                        "blocked",
                        "Prior worker heartbeat expired; completed artifacts were preserved",
                        {
                            "previous_updated_at": data.get("updated_at", 0),
                            "stale_after_seconds": stale_after_seconds,
                        },
                    )
                    self.set_status(
                        record,
                        "blocked",
                        "Previous worker stopped; existing artifacts are preserved for recovery",
                    )
                    recovered.append(run_id)
            except (RunBusyError, OSError, ValueError, KeyError, json.JSONDecodeError):
                continue
        return recovered

    def save(self, record: RunRecord) -> None:
        with self._save_lock:
            if self.is_archived(record.run_id):
                raise ValueError('项目已移除，不能写入或运行；请先恢复')
            self.run_dir(record.run_id).mkdir(parents=True, exist_ok=True)
            state_path = self.state_path(record.run_id)
            temporary_path = state_path.with_name(f"{state_path.name}.{uuid.uuid4().hex}.tmp")
            temporary_path.write_text(json.dumps(record.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
            try:
                for attempt in range(6):
                    try:
                        os.replace(temporary_path, state_path)
                        return
                    except PermissionError:
                        if attempt == 5:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            finally:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def set_status(self, record: RunRecord, status: str, message: str) -> None:
        if status not in RUN_STATES:
            raise ValueError(f"unknown status: {status}")
        record.status = status
        record.message = message
        record.updated_at = time.time()
        self.save(record)

    def append_event(self, record: RunRecord, step: str, status: str, message: str, extra: dict[str, Any] | None = None) -> None:
        event: dict[str, Any] = {"time": time.time(), "step": step, "status": status, "message": message}
        if extra:
            for key, value in extra.items():
                event[f"detail_{key}" if key in event else key] = value
        record.events.append(event)
        record.updated_at = time.time()
        self.save(record)
