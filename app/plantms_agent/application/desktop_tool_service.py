from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..infrastructure.process_executor import ProcessExecutor


class DesktopToolService:
    """Run bounded desktop support tools outside the presentation layer."""

    def __init__(self, config: AppConfig, executor: ProcessExecutor | None = None) -> None:
        self.config = config
        self.executor = executor or ProcessExecutor()

    def ensure_script_catalog(self) -> Path:
        out_dir = self.config.run_root / "_ui_script_catalog"
        catalog = out_dir / "script_role_catalog.csv"
        if catalog.exists():
            return catalog
        script = self.config.scripts_dir / "build_script_role_catalog.py"
        if not script.exists():
            return catalog
        out_dir.mkdir(parents=True, exist_ok=True)
        with (out_dir / "build_script_role_catalog.log").open(
            "w", encoding="utf-8", errors="replace"
        ) as log_handle:
            self.executor.run(
                [
                    str(self.config.python_exe),
                    str(script),
                    "--skill-dir",
                    str(self.config.skill_dir),
                    "--out-dir",
                    str(out_dir),
                ],
                log_handle,
                timeout_seconds=120,
            )
        return catalog

    def probe_dad(self, raw_wiff: Path, wavelengths: list[str]) -> dict[str, Any]:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        out_dir = self.config.app_data_dir / "diagnostics" / f"dad-probe-{stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        command = [
            str(self.config.python_exe),
            str(self.config.scripts_dir / "run_analyst_com_dad_export.py"),
            "--raw-wiff",
            str(raw_wiff),
            "--out-dir",
            str(out_dir),
            "--wavelengths",
            ",".join(wavelengths),
            "--width-nm",
            "4",
            "--tools-dir",
            str(self.config.tools_dir),
            "--timeout-seconds",
            "180",
        ]
        if self.config.peakview_exe:
            interop = self.config.peakview_exe.parent / "Interop.ExploreDataObjects.dll"
            if interop.is_file():
                command.extend(["--interop", str(interop)])
        log_path = out_dir / "dad_probe.log"
        with log_path.open("w", encoding="utf-8", errors="replace") as log_handle:
            returncode = self.executor.run(
                command, log_handle, timeout_seconds=210, poll_seconds=0.25
            )
        manifest_path = out_dir / "dad_auto_export_manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            details = log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
            manifest = {
                "status": "blocked_bridge_missing_response",
                "block_reason": details.strip() or f"DAD Bridge exited with code {returncode}",
            }
        manifest["diagnostic_dir"] = str(out_dir)
        manifest["returncode"] = returncode
        return manifest
