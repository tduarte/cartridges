# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Synthetic data and environment helpers shared by the test suite.

Nothing here touches the user's real library: every path is derived from the
`XDG_*_HOME` overrides that `tests/run.sh` sets, and every asset is generated at
run time rather than committed as a binary blob.
"""

import json
import os
import pwd
import unittest
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any

import gi

gi.require_versions({"Gtk": "4.0", "Adw": "1"})

from gi.events import GLibEventLoopPolicy
from gi.repository import Gio, GLib
from PIL import Image

from cartridges import (
    SETTINGS,
    STATE_SETTINGS,
    cover,
    errors,
    games,
    sgdb,
    sources,
)

# What a real v2.13.1 library holds, so a fixture looks like a file the old app
# actually wrote rather than one this app wrote.
SPEC_VERSION = 1.5


def guard_environment():
    """Fail loudly if the suite would write to the user's real data.

    `tests/run.sh` sets all four variables. Running the suite any other way is a
    mistake worth catching before the first file is written.
    """
    missing = [
        name
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")
        if not os.getenv(name)
    ]
    if missing:
        msg = f"refusing to run without {', '.join(missing)}; use tests/run.sh"
        raise RuntimeError(msg)

    if os.getenv("GSETTINGS_BACKEND") != "memory":
        msg = "refusing to run without GSETTINGS_BACKEND=memory; use tests/run.sh"
        raise RuntimeError(msg)

    # Not every path the app reads is under an XDG directory: `~/.steam`,
    # `~/.var/app` and `~/Desktop` are all resolved from `Path.home()`.
    if Path.home() == Path(pwd.getpwuid(os.getuid()).pw_dir):
        msg = "refusing to run against the real home directory; use tests/run.sh"
        raise RuntimeError(msg)


def data_dir() -> Path:
    """Get the app's data directory inside the fixture tree."""
    return Path(GLib.get_user_data_dir(), "cartridges")


def games_dir() -> Path:
    """Get the directory where game JSON lives inside the fixture tree."""
    return data_dir() / "games"


def covers_dir() -> Path:
    """Get the directory where covers live inside the fixture tree."""
    return data_dir() / "covers"


def reset():
    """Empty the fixture tree so each test starts from a known state."""
    for directory in (
        Path(GLib.get_user_data_dir()),
        Path(GLib.get_user_config_dir()),
        Path(GLib.get_user_cache_dir()),
        Path.home(),
    ):
        for child in directory.glob("*"):
            _remove(child)
        directory.mkdir(parents=True, exist_ok=True)

    # These outlive the tree they describe. Without clearing them a game one
    # test saved is still "on disk" as far as the next one can tell, and a
    # source loaded once is still in the model.
    games.stored.cache_clear()
    sources.get.cache_clear()
    sources.model.remove_all()

    # So does a key SteamGridDB refused, an error nothing has shown yet, and a
    # download the last test started and never finished.
    sgdb.forget()
    errors.drain()
    cover.downloads.reset()

    # The memory backend is per-process, not per-test: a source one test
    # switched off stays off for every test after it.
    for settings in (SETTINGS, STATE_SETTINGS):
        for key in settings.props.settings_schema.list_keys():
            settings.reset(key)


def _remove(path: Path):
    if path.is_dir() and not path.is_symlink():
        for child in path.iterdir():
            _remove(child)
        path.rmdir()
    else:
        path.unlink()


def game_data(game_id: str, source: str, name: str, **overrides: Any) -> dict[str, Any]:
    """Build a spec 1.5 game dict, as the v2.x app would have written it."""
    return {
        "added": 1700000000,
        "executable": "true",
        "game_id": game_id,
        "source": source,
        "hidden": False,
        "last_played": 0,
        "name": name,
        "developer": "",
        "removed": False,
        "blacklisted": False,
        "version": SPEC_VERSION,
    } | overrides


def write_game(data: dict[str, Any]) -> Path:
    """Write a game dict to the fixture games directory."""
    games_dir().mkdir(parents=True, exist_ok=True)
    path = games_dir() / f"{data['game_id']}.json"
    path.write_text(json.dumps(data, indent=4, sort_keys=True), encoding="utf-8")
    return path


def read_game(game_id: str) -> dict[str, Any]:
    """Read a game back from the fixture games directory."""
    path = games_dir() / f"{game_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def image(
    path: Path, size: tuple[int, int] = (200, 300), color: str = "purple"
) -> Path:
    """Write a single-frame image, its format inferred from the suffix."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def animation(path: Path, size: tuple[int, int] = (200, 300), frames: int = 3) -> Path:
    """Write a multi-frame GIF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    images = [
        Image.new("RGB", size, (i * 40 % 256, 0, 128)) for i in range(max(frames, 2))
    ]
    images[0].save(path, save_all=True, append_images=images[1:], duration=100, loop=0)
    return path


def svg(path: Path, size: tuple[int, int] = (200, 300)) -> Path:
    """Write an SVG, which PIL cannot open and GDK can."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size[0]}"'
        f' height="{size[1]}"><rect width="{size[0]}" height="{size[1]}"'
        ' fill="purple"/></svg>',
        encoding="utf-8",
    )
    return path


def not_none[T](value: T | None) -> T:
    """Return `value`, failing the test if it is `None`.

    `assertIsNotNone` asserts but does not narrow, so anything it guards is
    still optional to the type checker one line later.
    """
    if value is None:
        msg = "expected a value, got None"
        raise AssertionError(msg)

    return value


def desktop_entry(path: Path, **keys: str) -> Path:
    """Write a `[Desktop Entry]` file with the given keys."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = GLib.KeyFile()
    for key, value in keys.items():
        file.set_string("Desktop Entry", key, value)
    path.write_text(file.to_data()[0], encoding="utf-8")
    return path


@cache
def _application() -> Gio.Application:
    # One per process, deliberately. `register()` exports the app on the session
    # bus, and the export only goes away when the object is finalized -- which
    # a lingering reference anywhere (a captured traceback, for instance) can
    # delay past the next test, where registering again fails outright.
    app = Gio.Application(
        application_id="co.tduarte.Cartridges.Tests",
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    app.register()
    return app


@contextmanager
def application() -> Generator[Gio.Application]:
    """Register a bare `Gio.Application` and run a GLib-backed asyncio loop.

    Several source modules reach for `Gio.Application.get_default()` and
    `create_asyncio_task()`; headlessly that default is `None` and they raise
    `AttributeError`. This mirrors `cartridges/__main__.py` closely enough that
    they behave the way they do in the real app.
    """
    app = _application()

    with GLibEventLoopPolicy():
        yield app


class FixtureTestCase(unittest.TestCase):
    """Base case that isolates each test in a clean fixture tree."""

    def setUp(self):
        """Verify the environment and clear the fixture tree."""
        guard_environment()
        reset()
