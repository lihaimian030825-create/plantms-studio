from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class RunBusyError(RuntimeError):
    """Another process or thread owns this run's execution/cleanup lease."""


@contextmanager
def run_operation_lock(run_dir: Path) -> Iterator[None]:
    """Hold a nonblocking OS lease, automatically released even after a crash.

    The one-byte metadata file deliberately remains in place: unlinking it could
    allow two callers to lock different file objects at the same path.
    """
    lock_path = Path(run_dir) / ".operation.lock"
    if lock_path.exists() or lock_path.is_symlink():
        info = lock_path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("任务锁不能使用链接或目录联接")
    with lock_path.open("a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RunBusyError("任务正在执行或清理，请稍后重试") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
