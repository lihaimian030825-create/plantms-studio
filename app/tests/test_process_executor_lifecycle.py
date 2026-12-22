from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from plantms_agent.infrastructure.process_executor import ProcessExecutor


CHILD = """
import os, pathlib, sys, time
root = pathlib.Path(sys.argv[1])
with (root / 'intermediate.tmp').open('w') as handle:
    handle.write('synthetic lifecycle test only')
    handle.flush()
    (root / 'child.pid').write_text(str(os.getpid()))
    time.sleep(30)
"""
PARENT = """
import os, pathlib, subprocess, sys, time
root = pathlib.Path(sys.argv[1])
(root / 'parent.pid').write_text(str(os.getpid()))
child = subprocess.Popen([sys.executable, '-B', '-c', sys.argv[2], str(root)])
deadline = time.monotonic() + 10
while not (root / 'child.pid').exists():
    if time.monotonic() >= deadline:
        raise SystemExit(2)
    time.sleep(.02)
if sys.argv[3] == 'wait':
    time.sleep(30)
"""


@unittest.skipUnless(os.name == "nt", "Windows process-tree and file-lock regression")
class ProcessExecutorLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="plantms-process-lifecycle-")
        self.root = Path(self.directory.name)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self._cleanup_owned_fixtures)

    @staticmethod
    def _alive(pid: int) -> bool:
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.OpenProcess.restype = wintypes.HANDLE
        api.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = api.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            return bool(api.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == 259
        finally:
            api.CloseHandle(handle)

    def _cleanup_owned_fixtures(self) -> None:
        for name in ("parent.pid", "child.pid"):
            path = self.root / name
            if path.exists():
                pid = int(path.read_text())
                if self._alive(pid):
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
                    )

    def _run_tree(self, *, parent_exits: bool = False, on_tick=None, timeout: float = 3) -> int:
        command = [sys.executable, "-B", "-c", PARENT, str(self.root), CHILD,
                   "exit" if parent_exits else "wait"]
        with (self.root / "worker.log").open("w", encoding="utf-8") as handle:
            return ProcessExecutor().run(command, handle, poll_seconds=0.05,
                                         timeout_seconds=timeout, on_tick=on_tick)

    def _assert_tree_stopped_and_file_unlocked(self) -> None:
        for name in ("parent.pid", "child.pid"):
            path = self.root / name
            self.assertTrue(path.is_file(), f"Fixture did not start: {name}")
            pid = int(path.read_text())
            self.assertFalse(self._alive(pid), f"Fixture process {pid} survived execution")
        intermediate = self.root / "intermediate.tmp"
        self.assertTrue(intermediate.is_file())
        intermediate.unlink()  # Fails with PermissionError if a child still owns the file.
        self.assertFalse(intermediate.exists())

    def test_timeout_stops_descendants_and_releases_file_lock(self) -> None:
        started = time.monotonic()
        self.assertEqual(self._run_tree(), -1)
        self.assertLess(time.monotonic() - started, 15)
        self._assert_tree_stopped_and_file_unlocked()

    def test_progress_exception_preserves_error_and_stops_descendants(self) -> None:
        failure = PermissionError("synthetic progress-file lock")

        def broken_tick(_elapsed: float) -> None:
            if (self.root / "child.pid").is_file():
                raise failure

        with self.assertRaises(PermissionError) as raised:
            self._run_tree(on_tick=broken_tick, timeout=10)
        self.assertIs(raised.exception, failure)
        self._assert_tree_stopped_and_file_unlocked()

    def test_success_stops_lingering_descendant_without_changing_returncode(self) -> None:
        self.assertEqual(self._run_tree(parent_exits=True, timeout=10), 0)
        self._assert_tree_stopped_and_file_unlocked()

    def test_job_unavailable_falls_back_to_owned_pid_tree(self) -> None:
        with patch("plantms_agent.infrastructure.process_executor._WindowsJob", side_effect=OSError("job denied")):
            self.assertEqual(self._run_tree(), -1)
        self._assert_tree_stopped_and_file_unlocked()

    def test_normal_nonzero_exit_code_is_preserved(self) -> None:
        with (self.root / "worker.log").open("w", encoding="utf-8") as handle:
            code = ProcessExecutor().run([sys.executable, "-B", "-c", "raise SystemExit(7)"],
                                         handle, poll_seconds=0.05, timeout_seconds=10)
        self.assertEqual(code, 7)


if __name__ == "__main__":
    unittest.main()
