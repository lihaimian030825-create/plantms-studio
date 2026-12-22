#!/usr/bin/env python3
"""Probe PeakView GUI automation readiness with pywinauto.

This script intentionally does not claim candidate XIC evidence. It starts or
connects to PeakView, captures window/control information, and writes a
machine-readable status for the GUI automation route.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any


def resolve_peakview_exe(explicit: Path | None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(explicit)
    env_value = os.environ.get("PEAKVIEW_EXE")
    if env_value:
        candidates.append(Path(env_value))
    found = shutil.which("PeakView.exe")
    if found:
        candidates.append(Path(found))
    candidates.extend(
        [
            Path(r"C:\Program Files (x86)\AB SCIEX\PeakView\PeakView.exe"),
            Path(r"C:\Program Files\AB SCIEX\PeakView\PeakView.exe"),
            Path(r"C:\Program Files (x86)\SCIEX\PeakView\PeakView.exe"),
            Path(r"C:\Program Files\SCIEX\PeakView\PeakView.exe"),
        ]
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return explicit


def resolve_scan_file(raw_wiff: Path, explicit_scan: Path | None = None) -> tuple[Path | None, list[str]]:
    checked: list[str] = []
    candidates: list[Path] = []
    if explicit_scan:
        candidates.append(explicit_scan)
    candidates.extend(
        [
            Path(str(raw_wiff) + ".scan"),
            raw_wiff.with_suffix(raw_wiff.suffix + ".scan"),
            raw_wiff.parent / f"{raw_wiff.name}.scan",
        ]
    )
    for candidate in candidates:
        if str(candidate) not in checked:
            checked.append(str(candidate))
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate, checked
    return None, checked


def copy_raw_pair(raw_wiff: Path, work_dir: Path, raw_scan: Path | None = None) -> tuple[Path, dict[str, Any]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    target_wiff = work_dir / "sample_for_peakview.wiff"
    target_scan = work_dir / "sample_for_peakview.wiff.scan"
    shutil.copy2(raw_wiff, target_wiff)
    scan, checked = resolve_scan_file(raw_wiff, raw_scan)
    if scan and scan.exists():
        shutil.copy2(scan, target_scan)
    scan_status = "scan_pair_copied" if scan and target_scan.exists() and target_scan.stat().st_size > 0 else "missing_scan_for_peakview_xic"
    return target_wiff, {
        "scan_pair_status": scan_status,
        "scan_source": str(scan or ""),
        "scan_target": str(target_scan),
        "scan_target_exists": target_scan.exists(),
        "scan_candidates_checked": checked,
    }


def dump_windows(app: Any, out_dir: Path) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    for idx, win in enumerate(app.windows(), start=1):
        title = ""
        class_name = ""
        try:
            title = win.window_text()
        except Exception:
            pass
        try:
            class_name = win.class_name()
        except Exception:
            pass
        screenshot = ""
        try:
            image = win.capture_as_image()
            screenshot_path = out_dir / f"peakview_window_{idx:02d}.png"
            image.save(screenshot_path)
            screenshot = str(screenshot_path)
        except Exception:
            pass
        controls_path = out_dir / f"peakview_window_{idx:02d}_controls.txt"
        try:
            controls_path.write_text(win.print_control_identifiers(), encoding="utf-8")
        except Exception as exc:
            controls_path.write_text(f"control_dump_failed: {exc}", encoding="utf-8")
        windows.append(
            {
                "index": idx,
                "title": title,
                "class_name": class_name,
                "screenshot": screenshot,
                "controls": str(controls_path),
            }
        )
    return windows


def candidate_process_ids(process: subprocess.Popen[Any]) -> list[int]:
    ids = [process.pid]
    try:
        import psutil  # type: ignore

        for proc in psutil.process_iter(["pid", "name"]):
            name = str(proc.info.get("name") or "")
            if "peakview" in name.lower() and int(proc.info["pid"]) not in ids:
                ids.append(int(proc.info["pid"]))
    except Exception:
        pass
    return ids


def peakview_window_handles() -> list[dict[str, Any]]:
    handles: list[dict[str, Any]] = []
    try:
        import win32gui  # type: ignore
        import win32process  # type: ignore

        def callback(hwnd: int, _extra: Any) -> None:
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            if "peakview" not in title.lower():
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            handles.append({"hwnd": hwnd, "pid": pid, "title": title})

        win32gui.EnumWindows(callback, None)
    except Exception:
        pass
    return handles


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe PeakView GUI automation readiness.")
    parser.add_argument("--peakview-exe", type=Path)
    parser.add_argument("--raw-wiff", type=Path)
    parser.add_argument("--raw-scan", type=Path, help="Optional matching .wiff.scan file; required when it is not next to the WIFF.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--copy-raw-to-ascii-workdir", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=12.0)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.peakview_exe = resolve_peakview_exe(args.peakview_exe)
    if not args.peakview_exe or not args.peakview_exe.exists():
        manifest = {
            "status": "blocked_peakview_exe_missing",
            "peakview_exe": str(args.peakview_exe or ""),
            "resolution_rule": "Pass --peakview-exe or set PEAKVIEW_EXE.",
        }
        (args.out_dir / "peakview_gui_automation_probe.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(json.dumps(manifest, indent=2))
        return 2

    raw_for_launch = args.raw_wiff
    scan_pair: dict[str, Any] = {
        "scan_pair_status": "not_applicable_no_raw_copy",
        "scan_source": "",
        "scan_target": "",
        "scan_target_exists": False,
        "scan_candidates_checked": [],
    }
    if raw_for_launch and args.copy_raw_to_ascii_workdir:
        raw_for_launch, scan_pair = copy_raw_pair(raw_for_launch, args.out_dir / "ascii_raw", args.raw_scan)

    command = [str(args.peakview_exe)]
    if raw_for_launch:
        command.append(str(raw_for_launch))
    process = subprocess.Popen(command)
    time.sleep(args.wait_seconds)

    try:
        from pywinauto import Application
    except Exception as exc:
        manifest = {
            "status": "blocked_pywinauto_import_failed",
            "error": repr(exc),
            "command": command,
            "pid": process.pid,
        }
        (args.out_dir / "peakview_gui_automation_probe.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(json.dumps(manifest, indent=2))
        return 2

    windows: list[dict[str, Any]] = []
    status = "blocked_peakview_window_not_found"
    error = ""
    connected_pid = None
    for pid in candidate_process_ids(process):
        for backend in ("uia", "win32"):
            try:
                app = Application(backend=backend).connect(process=pid)
                windows = dump_windows(app, args.out_dir / f"{backend}_pid_{pid}_windows")
                if windows:
                    status = "complete_peakview_gui_window_probe"
                    connected_pid = pid
                    break
            except Exception as exc:
                error = repr(exc)
        if windows:
            break
    if not windows:
        for handle in peakview_window_handles():
            hwnd = int(handle["hwnd"])
            for backend in ("uia", "win32"):
                try:
                    app = Application(backend=backend).connect(handle=hwnd)
                    windows = dump_windows(app, args.out_dir / f"{backend}_hwnd_{hwnd}_windows")
                    if windows:
                        status = "complete_peakview_gui_window_probe"
                        connected_pid = int(handle["pid"])
                        break
                except Exception as exc:
                    error = repr(exc)
            if windows:
                break

    manifest = {
        "status": status,
        "peakview_exe": str(args.peakview_exe),
        "raw_wiff": str(args.raw_wiff or ""),
        "raw_for_launch": str(raw_for_launch or ""),
        "scan_pair": scan_pair,
        "command": command,
        "pid": process.pid,
        "connected_pid": connected_pid,
        "peakview_window_handles": peakview_window_handles(),
        "windows": windows,
        "error": error,
        "candidate_xic_export_status": "not_attempted_probe_only",
        "next_step": "Use captured control identifiers to implement deterministic menu/dialog actions for TIC/XIC export.",
    }
    (args.out_dir / "peakview_gui_automation_probe.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if status.startswith("complete") else 2


if __name__ == "__main__":
    raise SystemExit(main())
