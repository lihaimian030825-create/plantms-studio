from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

from .config import AppConfig


def library_dir(config: AppConfig) -> Path:
    return config.knowledge_base_dir / "spectral_libraries"


def read_library_catalog(config: AppConfig) -> dict[str, Any]:
    path = library_dir(config) / "spectral_library_catalog.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "blocked_missing_input", "library_count": 0, "libraries": []}


def import_spectral_libraries(
    config: AppConfig,
    files: Iterable[str | Path],
    source_name: str = "user_import",
    version: str = "unversioned",
) -> dict[str, Any]:
    paths = [Path(item) for item in files]
    if not paths:
        raise ValueError("no_library_files")
    out_dir = config.knowledge_base_dir / "spectral_library_imports" / time.strftime("%Y%m%d_%H%M%S")
    command = [
        str(config.python_exe),
        str(config.scripts_dir / "manage_spectral_library.py"),
        "--library-dir",
        str(library_dir(config)),
        "--out-dir",
        str(out_dir),
        "--import-files",
        *[str(path) for path in paths],
        "--source-name",
        source_name,
        "--version",
        version,
    ]
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    result = subprocess.run(command, **kwargs)
    manifest_path = out_dir / "spectral_library_import_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"library_import_manifest_missing:{result.returncode}") from exc
    manifest["returncode"] = result.returncode
    manifest["catalog"] = read_library_catalog(config)
    return manifest


def massbank_install_command(config: AppConfig, out_dir: Path, max_records: int = 600) -> list[str]:
    return [
        str(config.python_exe),
        str(config.scripts_dir / "install_massbank_public_library.py"),
        "--library-dir",
        str(library_dir(config)),
        "--out-dir",
        str(out_dir),
        "--max-records",
        str(max_records),
        "--download-workers",
        "6",
    ]


def start_massbank_plant_phenolics_install(
    config: AppConfig,
    max_records: int = 600,
) -> tuple[subprocess.Popen[str], Path]:
    out_dir = config.knowledge_base_dir / "spectral_library_imports" / f"massbank_{time.strftime('%Y%m%d_%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    process = subprocess.Popen(massbank_install_command(config, out_dir, max_records), **kwargs)
    return process, out_dir / "public_library_install_manifest.json"
