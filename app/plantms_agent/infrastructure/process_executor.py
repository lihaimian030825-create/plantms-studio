from __future__ import annotations

import os
import signal
import subprocess
import time
from collections.abc import Callable
from typing import TextIO


def _window_kwargs() -> dict[str, int]:
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


class _WindowsJob:
    """Own a worker's descendants without resolving or killing processes by name."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", ctypes.c_ulonglong * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        class Accounting(ctypes.Structure):
            _fields_ = [
                ("Times", ctypes.c_longlong * 4),
                ("TotalPageFaultCount", wintypes.DWORD),
                ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD),
                ("TotalTerminatedProcesses", wintypes.DWORD),
            ]

        self.ctypes = ctypes
        self.accounting_type = Accounting
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def assign(self, process: subprocess.Popen[str]) -> None:
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise self.ctypes.WinError(self.ctypes.get_last_error())

    def close(self) -> None:
        if not self.handle:
            return
        try:
            # Termination is asynchronous; wait briefly for handles held by members
            # to be released before a completed run can clean its intermediate files.
            self.api.TerminateJobObject(self.handle, 1)
            deadline = time.monotonic() + 5.0
            accounting = self.accounting_type()
            while self.api.QueryInformationJobObject(
                self.handle, 1, self.ctypes.byref(accounting), self.ctypes.sizeof(accounting), None
            ) and accounting.ActiveProcesses:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        finally:
            self.api.CloseHandle(self.handle)
            self.handle = None


def _stop_owned_process(process: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        # Keep the original Popen handle alive and only target its PID while it is
        # running. Never look up executable names or terminate unrelated workers.
        if process.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    **_window_kwargs(),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
    else:
        # Each non-Windows worker is launched in its own session.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)


class ProcessExecutor:
    """Small process adapter; application code owns events and scientific state."""

    def run(
        self,
        command: list[str],
        log_handle: TextIO,
        *,
        poll_seconds: float = 1.0,
        on_tick: Callable[[float], None] | None = None,
        timeout_seconds: float | None = None,
    ) -> int:
        started = time.monotonic()
        job = None
        process = None
        try:
            if os.name == "nt":
                try:
                    job = _WindowsJob()
                except OSError:
                    pass  # A restricted host may disallow jobs; retain PID-tree cleanup.
            process = subprocess.Popen(
                command,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                text=True,
                env=_environment(),
                start_new_session=os.name != "nt",
                **_window_kwargs(),
            )
            if job is not None:
                try:
                    # Associate immediately after launch, before the first poll or callback.
                    job.assign(process)
                except OSError:
                    job.close()
                    job = None
            while process.poll() is None:
                time.sleep(max(0.05, poll_seconds))
                elapsed = time.monotonic() - started
                if on_tick is not None:
                    on_tick(elapsed)
                if timeout_seconds is not None and elapsed >= timeout_seconds:
                    return -1
            return int(process.wait(timeout=5))
        finally:
            # Also runs for progress/state-write errors and KeyboardInterrupt.
            if job is not None:
                job.close()
            if process is not None:
                _stop_owned_process(process)
