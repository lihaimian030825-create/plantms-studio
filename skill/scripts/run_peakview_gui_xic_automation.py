#!/usr/bin/env python3
"""Automate bounded candidate-level PeakView GUI XIC screenshot capture.

This script lands row-level PeakView GUI evidence. It intentionally treats text
export as optional unless a non-empty file is created; screenshots are accepted
only when written for the active candidate row.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def require_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("PeakView GUI automation requires Windows.")


def import_gui_modules() -> tuple[Any, Any, Any, Any, Any]:
    try:
        from PIL import ImageGrab
        from pywinauto import Application, keyboard, mouse
        import win32con
        import win32gui
    except Exception as exc:  # pragma: no cover - environment-specific
        raise RuntimeError(f"Missing GUI automation dependency: {exc}") from exc
    return Application, keyboard, mouse, ImageGrab, (win32gui, win32con)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "candidate"))[:90] or "candidate"


def first(row: dict[str, str], names: list[str]) -> str:
    lowered = {key.lower().strip(): key for key in row}
    for name in names:
        if row.get(name) not in ("", None):
            return str(row[name]).strip()
        key = lowered.get(name.lower())
        if key and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def as_float(value: str, default: float | None = None) -> float | None:
    try:
        return float(str(value).strip())
    except Exception:
        return default


def normalize_targets(rows: list[dict[str, str]], max_candidates: int) -> list[dict[str, str]]:
    targets: list[dict[str, str]] = []
    for idx, row in enumerate(rows, start=1):
        mz = first(row, ["center_mz", "mz", "precursor_mz", "candidate_mz", "Average Mz"])
        if as_float(mz) is None:
            continue
        width = first(row, ["mass_width_da", "width_da", "width", "xic_width_da"]) or "0.04"
        feature_id = first(row, ["feature_id", "candidate_peak_id", "Alignment ID", "PeakID", "id"]) or f"candidate_{idx:04d}"
        review_id = first(row, ["review_id"]) or f"PVXIC_{len(targets) + 1:04d}_{safe_name(feature_id)}"
        name = first(row, ["candidate_name", "refined_compound_name", "annotation", "compound", "Name"])
        targets.append(
            {
                "review_id": review_id,
                "feature_id": feature_id,
                "candidate_name": name,
                "center_mz": f"{as_float(mz, 0.0):.6f}",
                "mass_width_da": f"{as_float(width, 0.04):.6f}",
            }
        )
        if max_candidates and len(targets) >= max_candidates:
            break
    return targets


def find_peakview_exe(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env_peakview = os.environ.get("PLANTMS_PEAKVIEW_EXE") or os.environ.get("PEAKVIEW_EXE")
    if env_peakview:
        candidates.append(Path(env_peakview))
    candidates.extend(
        [
            Path(r"C:\Program Files\SCIEX\PeakView\PeakView.exe"),
            Path(r"C:\Program Files (x86)\SCIEX\PeakView\PeakView.exe"),
        ]
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise RuntimeError("PeakView.exe not found.")


def connect_or_start_peakview(Application: Any, peakview_exe: Path, timeout: int) -> Any:
    try:
        return Application(backend="win32").connect(path=str(peakview_exe), timeout=3)
    except Exception:
        subprocess.Popen([str(peakview_exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + timeout
    last_exc: Exception | None = None
    while time.time() < deadline:
        try:
            return Application(backend="win32").connect(path=str(peakview_exe), timeout=3)
        except Exception as exc:
            last_exc = exc
            time.sleep(1)
    raise RuntimeError(f"PeakView did not start: {last_exc}")


def visible_window(app: Any, title_contains: str) -> Any | None:
    for win in app.windows():
        try:
            if title_contains in win.window_text() and win.is_visible():
                return win
        except Exception:
            continue
    return None


def main_window(app: Any) -> Any:
    candidates = []
    for win in app.windows():
        try:
            title = win.window_text()
            class_name = win.class_name()
            if "PeakView" in title and win.is_visible() and "GDI+" not in title and "GDI+" not in class_name:
                candidates.append(win)
        except Exception:
            continue
    if not candidates:
        raise RuntimeError("No visible PeakView main window found.")
    primary = [win for win in candidates if win.window_text().startswith("PeakView -")]
    if primary:
        candidates = primary
    enabled = [win for win in candidates if win.is_enabled()]
    return enabled[0] if enabled else candidates[0]


def set_folder_picker_path(folder_dlg: Any, folder: Path, win32: tuple[Any, Any]) -> None:
    win32gui, win32con = win32
    edits = folder_dlg.children(class_name="Edit")
    if not edits:
        raise RuntimeError("Folder picker Edit control not found.")
    win32gui.SendMessage(edits[0].handle, win32con.WM_SETTEXT, 0, str(folder))


def open_wiff_if_needed(app: Any, keyboard: Any, raw_wiff: Path, win32: tuple[Any, Any]) -> str:
    raw_name = raw_wiff.name
    current = main_window(app).window_text()
    if raw_name in current:
        return "already_open"

    win = main_window(app)
    win.set_focus()
    keyboard.send_keys("^o")
    time.sleep(1.5)
    sel = visible_window(app, "Select Sample")
    if sel is None:
        raise RuntimeError("Select Sample dialog did not open.")
    for child in sel.children():
        if child.window_text() == "Browse...":
            child.click_input()
            break
    time.sleep(1.0)
    folder_dlg = next((w for w in app.windows() if w.class_name() == "#32770" and w.is_visible()), None)
    if folder_dlg is None:
        raise RuntimeError("PeakView folder picker did not open.")
    set_folder_picker_path(folder_dlg, raw_wiff.parent, win32)
    for button in folder_dlg.children(class_name="Button"):
        if button.window_text() in ("OK", "确定", "ȷ��"):
            button.click_input()
            break
    time.sleep(2.0)

    sel = visible_window(app, "Select Sample")
    if sel is None:
        raise RuntimeError("Select Sample dialog disappeared before WIFF selection.")
    trees = [child for child in sel.children() if "SysTreeView32" in child.class_name()]
    if not trees:
        raise RuntimeError("Select Sample tree not found.")
    tree = trees[0]
    try:
        item = tree.get_item("\\" + raw_wiff.parent.name + "\\" + raw_wiff.name)
        item.select()
    except Exception:
        rect = tree.rectangle()
        # Fallback: first WIFF row under the source folder.
        from pywinauto import mouse as pywinauto_mouse

        pywinauto_mouse.click(coords=(rect.left + 150, rect.top + 45))
    for child in sel.children():
        if child.window_text() == "OK":
            child.click_input()
            break
    time.sleep(5.0)
    # Close the modal selector if the raw file loaded but the selector remains.
    sel = visible_window(app, "Select Sample")
    if sel is not None:
        for child in sel.children():
            if child.window_text() == "Cancel":
                child.click_input()
                break
        time.sleep(1.0)
    if raw_name not in main_window(app).window_text():
        raise RuntimeError(f"PeakView did not load active WIFF: {raw_name}")
    return "opened_by_gui"


def choose_ms1_experiment(app: Any, mouse: Any) -> None:
    exp = visible_window(app, "Select Experiment")
    if exp is None:
        return
    lists = [child for child in exp.children() if "SysListView32" in child.class_name()]
    if lists:
        rect = lists[0].rectangle()
        mouse.click(coords=(rect.left + 80, rect.top + 20))
        time.sleep(0.2)
    for child in exp.children():
        if child.window_text() == "OK":
            child.click_input()
            break
    time.sleep(1.5)


def open_xic_dialog(app: Any, keyboard: Any, mouse: Any) -> Any:
    win = main_window(app)
    win.set_focus()
    keyboard.send_keys("^e")
    time.sleep(2.0)
    choose_ms1_experiment(app, mouse)
    deadline = time.time() + 10
    while time.time() < deadline:
        dlg = visible_window(app, "Specify XIC Ranges")
        if dlg is not None:
            return dlg
        time.sleep(0.5)
    raise RuntimeError("Specify XIC Ranges dialog did not open.")


def paste_xic_target(dlg: Any, keyboard: Any, mouse: Any, target: dict[str, str]) -> None:
    try:
        dlg.move_window(x=600, y=80, width=800, height=720, repaint=True)
    except Exception:
        pass
    time.sleep(0.5)
    rect = dlg.rectangle()
    center_mz = float(target["center_mz"])
    width = float(target["mass_width_da"])
    label = safe_name(target["review_id"]).replace("_MGF_", "_")
    text = f"{center_mz:.6f}\t{width:.3f}\t{label}"
    import win32clipboard

    win32clipboard.OpenClipboard()
    win32clipboard.EmptyClipboard()
    win32clipboard.SetClipboardText(text)
    win32clipboard.CloseClipboard()
    # First data row, center column. PeakView's grid is custom and not exposed
    # through UIA; coordinates are relative to the dialog bounds.
    mouse.click(coords=(rect.left + 105, rect.top + 62))
    time.sleep(0.2)
    keyboard.send_keys("^a{DELETE}^v")
    time.sleep(0.8)


def accept_xic_dialog(dlg: Any) -> None:
    for child in dlg.children():
        if child.window_text() == "OK":
            child.click_input()
            return
    raise RuntimeError("Specify XIC Ranges OK button not found.")


def capture_screenshot(app: Any, ImageGrab: Any, out_file: Path) -> str:
    win = main_window(app)
    win.set_focus()
    try:
        win.move_window(x=520, y=80, width=980, height=760, repaint=True)
    except Exception:
        pass
    time.sleep(1.0)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab().save(str(out_file))
    return win.window_text()


def wait_for_uia_child(parent: Any, predicate: Any, timeout_seconds: float) -> Any | None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            for child in parent.children():
                if predicate(child):
                    return child
        except Exception:
            pass
        time.sleep(0.25)
    return None


def uia_main_window(Application: Any, app: Any) -> Any:
    win = main_window(app)
    try:
        pid = win.process_id()
    except Exception:
        pid = win.element_info.process_id
    uia_app = Application(backend="uia").connect(process=pid)
    matches = [w for w in uia_app.windows() if w.window_text().startswith("PeakView") and w.is_visible()]
    if not matches:
        raise RuntimeError("PeakView UIA main window not found.")
    return matches[0]


def click_export_data_as_text(Application: Any, app: Any, keyboard: Any, mouse: Any) -> Any:
    win = uia_main_window(Application, app)
    win.set_focus()
    keyboard.send_keys("{ESC}")
    time.sleep(0.2)
    keyboard.send_keys("%f")
    file_menu = wait_for_uia_child(win, lambda c: c.window_text() == "FileDropDown", 3)
    if file_menu is None:
        menu_bar = next((c for c in win.children() if c.element_info.control_type == "MenuBar"), None)
        if menu_bar is None:
            raise RuntimeError("PeakView menu bar not found for Data as Text export.")
        file_item = next((item for item in menu_bar.children() if item.window_text() == "File"), None)
        if file_item is None:
            raise RuntimeError("PeakView File menu item not found.")
        file_item.click_input()
        file_menu = wait_for_uia_child(win, lambda c: c.window_text() == "FileDropDown", 3)
    if file_menu is None:
        raise RuntimeError("PeakView FileDropDown did not open.")
    rect = file_menu.rectangle()
    # PeakView's WinForms menu does not reliably expose Export submenu items.
    # Use coordinates relative to the detected menu rectangle, not screen globals.
    mouse.move(coords=(rect.left + 95, rect.top + 261))
    export_menu = wait_for_uia_child(win, lambda c: c.window_text() == "ExportDropDown", 3)
    if export_menu is None:
        raise RuntimeError("PeakView ExportDropDown did not open.")
    export_rect = export_menu.rectangle()
    mouse.click(coords=(export_rect.left + 110, export_rect.top + 18))
    dlg = wait_for_uia_child(
        win,
        lambda c: c.class_name() == "#32770" and bool(c.window_text()),
        5,
    )
    if dlg is None:
        raise RuntimeError("PeakView Data as Text save dialog did not open.")
    return dlg


def save_peakview_text_export(dlg: Any, out_file: Path) -> None:
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if out_file.exists():
        out_file.unlink()
    edit = next(
        (
            d
            for d in dlg.descendants()
            if d.element_info.control_type == "Edit" and d.element_info.automation_id == "1001"
        ),
        None,
    )
    if edit is None:
        raise RuntimeError("PeakView Data as Text filename edit control not found.")
    edit.set_focus()
    edit.set_edit_text(str(out_file))
    save_button = next(
        (
            d
            for d in dlg.descendants()
            if d.element_info.control_type == "Button"
            and (d.element_info.automation_id == "1" or "Save" in d.window_text() or "保存" in d.window_text())
        ),
        None,
    )
    if save_button is None:
        raise RuntimeError("PeakView Data as Text save button not found.")
    save_button.click_input()
    deadline = time.time() + 10
    while time.time() < deadline:
        if out_file.exists() and out_file.stat().st_size > 0:
            return
        time.sleep(0.4)
    raise RuntimeError(f"PeakView Data as Text export was not written: {out_file}")


def export_current_xic_text(Application: Any, app: Any, keyboard: Any, mouse: Any, out_file: Path) -> Path:
    dlg = click_export_data_as_text(Application, app, keyboard, mouse)
    save_peakview_text_export(dlg, out_file)
    return out_file


def validate_outputs(
    python_exe: str,
    skill_dir: Path,
    raw_wiff: Path,
    out_dir: Path,
    screenshots: list[Path],
    xic_exports: list[Path],
) -> dict[str, Any]:
    validation_dir = out_dir / "validated_peakview_gui_exports"
    cmd = [
        python_exe,
        str(skill_dir / "scripts" / "validate_peakview_vendor_exports.py"),
        "--out-dir",
        str(validation_dir),
        "--raw-wiff",
        str(raw_wiff),
    ]
    for path in xic_exports:
        cmd.extend(["--xic-export", str(path)])
    for path in screenshots:
        cmd.extend(["--screenshot", str(path)])
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return {
        "cmd": cmd,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "manifest": str(validation_dir / "peakview_vendor_export_manifest.json"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run bounded PeakView GUI candidate XIC screenshot automation.")
    parser.add_argument("--raw-wiff", required=True, type=Path)
    parser.add_argument("--targets", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--peakview-exe")
    parser.add_argument("--max-candidates", type=int, default=1)
    parser.add_argument("--startup-timeout-seconds", type=int, default=45)
    parser.add_argument("--skill-dir", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--python-exe", default=sys.executable)
    parser.add_argument(
        "--export-text",
        action="store_true",
        help="Also export the active candidate XIC through File > Export > Data as Text.",
    )
    args = parser.parse_args()

    require_windows()
    Application, keyboard, mouse, ImageGrab, win32 = import_gui_modules()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    screenshot_dir = args.out_dir / "screenshots"
    text_export_dir = args.out_dir / "text_exports"

    peakview_exe = find_peakview_exe(args.peakview_exe)
    targets = normalize_targets(read_csv(args.targets), args.max_candidates)
    rows: list[dict[str, Any]] = []
    screenshots: list[Path] = []
    xic_exports: list[Path] = []
    manifest: dict[str, Any] = {
        "status": "blocked_missing_artifact",
        "raw_wiff": str(args.raw_wiff),
        "targets": str(args.targets),
        "out_dir": str(args.out_dir),
        "peakview_exe": str(peakview_exe),
        "candidate_count_requested": len(targets),
        "rows": rows,
    }
    try:
        app = connect_or_start_peakview(Application, peakview_exe, args.startup_timeout_seconds)
        open_status = open_wiff_if_needed(app, keyboard, args.raw_wiff, win32)
        for target in targets:
            row = dict(target)
            row["open_status"] = open_status
            try:
                dlg = open_xic_dialog(app, keyboard, mouse)
                paste_xic_target(dlg, keyboard, mouse, target)
                accept_xic_dialog(dlg)
                time.sleep(4.0)
                screenshot = screenshot_dir / f"{safe_name(target['review_id'])}_xic.png"
                title = capture_screenshot(app, ImageGrab, screenshot)
                text_export = text_export_dir / f"{safe_name(target['review_id'])}_xic.txt"
                text_export_status = "not_attempted"
                text_export_error = ""
                if args.export_text:
                    try:
                        export_current_xic_text(Application, app, keyboard, mouse, text_export)
                        text_export_status = "complete_candidate_xic_text_export"
                        xic_exports.append(text_export)
                    except Exception as exc:
                        text_export_status = "blocked_peakview_gui_text_export_failed"
                        text_export_error = str(exc)
                row.update(
                    {
                        "status": "complete_candidate_xic_text_export"
                        if text_export_status == "complete_candidate_xic_text_export"
                        else "complete_candidate_xic_screenshot",
                        "screenshot": str(screenshot),
                        "screenshot_exists": screenshot.exists() and screenshot.stat().st_size > 0,
                        "peakview_window_title": title,
                        "text_export_status": text_export_status,
                        "text_export": str(text_export),
                        "text_export_exists": text_export.exists() and text_export.stat().st_size > 0,
                        "text_export_error": text_export_error,
                    }
                )
                screenshots.append(screenshot)
            except Exception as exc:
                row.update({"status": "blocked_peakview_gui_xic_row_failed", "error": str(exc)})
            rows.append(row)
        completed_screenshots = [
            row
            for row in rows
            if row.get("status") in ("complete_candidate_xic_screenshot", "complete_candidate_xic_text_export")
        ]
        completed_text = [row for row in rows if row.get("status") == "complete_candidate_xic_text_export"]
        validation = validate_outputs(args.python_exe, args.skill_dir, args.raw_wiff, args.out_dir, screenshots, xic_exports)
        manifest.update(
            {
                "status": "complete_candidate_xic_text_export_batch"
                if completed_text and len(completed_text) == len(targets)
                else "complete_candidate_xic_screenshot_batch"
                if completed_screenshots and len(completed_screenshots) == len(targets)
                else "usable_partial_candidate_xic_screenshot_batch",
                "candidate_count_completed": len(completed_screenshots),
                "candidate_text_export_count_completed": len(completed_text),
                "validation": validation,
                "interpretation": (
                    "PeakView GUI wrote row-level candidate XIC evidence for review. "
                    "Text export is claimed complete only for rows with non-empty Data as Text files."
                ),
            }
        )
    except Exception as exc:
        manifest.update({"status": "blocked_peakview_gui_automation_failed", "error": str(exc)})

    write_csv(args.out_dir / "peakview_gui_xic_automation_status.csv", rows)
    (args.out_dir / "peakview_gui_xic_automation_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({k: manifest[k] for k in ["status", "candidate_count_requested"] if k in manifest}, indent=2))
    return 0 if manifest["status"].startswith("complete_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
