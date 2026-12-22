from __future__ import annotations

import faulthandler
import json
import logging
import os
import sys
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from . import __version__
from .config import AppConfig


LOGGER_NAME = "plantms"


def configure_runtime_logging(config: AppConfig | None = None) -> tuple[logging.Logger, Path]:
    config = config or AppConfig.load()
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = config.logs_dir / "plantms-studio.log"

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    if not any(isinstance(handler, RotatingFileHandler) for handler in logger.handlers):
        handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)

    fault_path = config.logs_dir / "python-fault.log"
    fault_handle = fault_path.open("a", encoding="utf-8")
    faulthandler.enable(file=fault_handle, all_threads=True)
    setattr(logger, "_plantms_fault_handle", fault_handle)

    logger.info(
        "application_start version=%s python=%s frozen=%s cwd=%s",
        __version__,
        sys.version.split()[0],
        bool(getattr(sys, "frozen", False)),
        Path.cwd(),
    )
    return logger, log_path


def write_crash_record(config: AppConfig, exc_type: type[BaseException], exc: BaseException, tb: Any) -> Path:
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    path = config.logs_dir / "last-crash.json"
    payload = {
        "schema_version": 1,
        "application": "PlantMS Studio",
        "version": __version__,
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "exception_type": exc_type.__name__,
        "message": str(exc),
        "traceback": "".join(traceback.format_exception(exc_type, exc, tb)),
        "python": sys.version,
        "executable": sys.executable,
        "platform": sys.platform,
        "pid": os.getpid(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path

