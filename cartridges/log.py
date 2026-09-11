# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023 Geoffrey Coulaud
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Application logging.

Deliberately not named `logging.py`: `sources/steam.py` does `import logging`,
and a module of that name inside the package would shadow the standard library
for it.

Every run writes a fresh file under `$XDG_CACHE_HOME/cartridges/logs/`, keeping
the previous two. `Adw.AboutDialog` surfaces its path as debug info, which is
what makes a bug report from a user actionable.
"""

import logging
import logging.config
import logging.handlers
import os
import platform
import sys
from pathlib import Path
from typing import Any

from gi.repository import GLib

from .config import APP_ID, PROFILE

LOG_DIR = Path(GLib.get_user_cache_dir(), "cartridges", "logs")
LOG_FILE = LOG_DIR / "cartridges.log"

_BACKUP_COUNT = 2

# Chatty at DEBUG and never about anything the user did.
_LIBRARIES = ("PIL", "urllib3", "asyncio")

_logger = logging.getLogger(__name__)


class _SessionFileHandler(logging.handlers.RotatingFileHandler):
    """A file handler that starts a new file on every run."""

    def __init__(self, filename: Path, backup_count: int):
        filename.parent.mkdir(parents=True, exist_ok=True)
        # Roll before the first record rather than on a size limit, so one file
        # is exactly one session. An empty file means nothing was logged last
        # time, and is worth reusing rather than rotating away a real log.
        rotate = filename.is_file() and filename.stat().st_size > 0

        super().__init__(filename, backupCount=backup_count, delay=True)

        if rotate:
            self.doRollover()


def setup():
    """Configure logging. Call once, before anything else can log."""
    development = PROFILE == "development"
    app_level = os.getenv("LOGLEVEL", "DEBUG" if development else "INFO").upper()
    lib_level = os.getenv("LIBLOGLEVEL", "INFO" if development else "WARNING").upper()

    handlers: dict[str, dict[str, Any]] = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "console",
            "level": app_level,
        },
        "library": {
            "class": "logging.StreamHandler",
            "formatter": "console",
            "level": lib_level,
        },
    }

    # A log file is a convenience, never a reason to fail to start.
    file_error: OSError | None = None
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        file_error = error
    else:
        handlers["file"] = {
            "()": _SessionFileHandler,
            "filename": LOG_FILE,
            "backup_count": _BACKUP_COUNT,
            "formatter": "file",
            "level": "DEBUG",
        }

    shared = [name for name in ("file",) if name in handlers]

    logging.config.dictConfig({
        "version": 1,
        # Module-level `getLogger` calls have already run by the time this does.
        "disable_existing_loggers": False,
        "formatters": {
            "file": {
                "format": "%(asctime)s %(levelname)-8s %(name)s: %(message)s",
                "datefmt": "%H:%M:%S",
            },
            "console": {"format": "%(levelname)s %(name)s: %(message)s"},
        },
        "handlers": handlers,
        "loggers": {
            name: {
                "handlers": ["library", *shared],
                "propagate": False,
                "level": "WARNING",
            }
            for name in _LIBRARIES
        },
        "root": {"level": "NOTSET", "handlers": ["console", *shared]},
    })

    if file_error:
        _logger.warning("No log file: %s", file_error)

    _log_environment()


def debug_info() -> str:
    """Get the environment summary for `Adw.AboutDialog`.

    This is the block a user copies into a bug report, so it names the log file
    rather than making them find it.
    """
    return "\n".join((
        f"{APP_ID} ({PROFILE})",
        f"Python: {sys.version.replace(chr(10), ' ')}",
        f"Platform: {platform.platform()}",
        f"Sandboxed: {Path('/.flatpak-info').exists()}",
        f"Log file: {LOG_FILE}",
    ))


def _log_environment():
    for line in debug_info().splitlines():
        _logger.debug("%s", line)
