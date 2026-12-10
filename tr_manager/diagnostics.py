"""Structured diagnostic logging for CLI and desktop operations."""

from __future__ import annotations

import json
import logging
import logging.handlers
import platform
import sys
import traceback
from pathlib import Path
from typing import Any

from .library import get_app_config_dir


_LOGGER: logging.Logger | None = None


def get_diagnostics_dir() -> str:
    path = Path(get_app_config_dir()) / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def get_logger() -> logging.Logger:
    global _LOGGER
    if _LOGGER is not None:
        return _LOGGER
    logger = logging.getLogger("tr_manager")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        log_path = Path(get_diagnostics_dir()) / "tr-manager.log"
        handler = logging.handlers.RotatingFileHandler(
            log_path,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    _LOGGER = logger
    return logger


def log_exception(event: str, exc: BaseException, **fields: Any) -> None:
    try:
        get_logger().error(
            json.dumps(
                {
                    "event": event,
                    "error": str(exc),
                    "exception": exc.__class__.__name__,
                    "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
                    **fields,
                },
                ensure_ascii=False,
            )
        )
    except Exception:
        pass


def diagnostics_summary() -> str:
    return "\n".join(
        [
            f"Platform: {platform.platform()}",
            f"Python: {sys.version.split()[0]}",
            f"Executable: {sys.executable}",
            f"Log directory: {get_diagnostics_dir()}",
        ]
    )
