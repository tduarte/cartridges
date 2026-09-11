# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel

import json
import logging
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, NamedTuple, Self, cast

from gi.repository import Gdk, Gio, GObject

from . import DATA_DIR

GAMES_DIR = DATA_DIR / "games"

_logger = logging.getLogger(__name__)


class _GameProp(NamedTuple):
    name: str
    # A tuple, not a `type | UnionType`: `isinstance` raises rather than
    # answering when a union holds a parameterized generic such as `list[str]`,
    # and `from_data` is called inside an `except TypeError` that would read
    # that crash as a failed validation and silently drop the game.
    types: tuple[type, ...]
    required: bool = False
    editable: bool = False


# `bool` values also accept `int` and `float` also accepts `int` because that is
# what the v2.x app wrote: JSON `0`/`1` for flags, and a bare `2` for a version
# it declared as a float.
PROPERTIES: tuple[_GameProp, ...] = (
    _GameProp("added", (int,)),
    _GameProp("executable", (str, list), required=True, editable=True),
    _GameProp("game_id", (str,), required=True),
    _GameProp("source", (str,), required=True),
    _GameProp("hidden", (bool, int)),
    _GameProp("last_played", (int,)),
    _GameProp("name", (str,), required=True, editable=True),
    _GameProp("developer", (str,), editable=True),
    _GameProp("removed", (bool, int)),
    _GameProp("blacklisted", (bool, int)),
    _GameProp("version", (float, int)),
)

_FLAGS = ("hidden", "removed", "blacklisted")

_SPEC_VERSION = 2.0


class Game(Gio.SimpleActionGroup):
    """Game data class."""

    __gtype_name__ = __qualname__

    added = GObject.Property(type=int)
    executable = GObject.Property(type=str)
    game_id = GObject.Property(type=str)
    source = GObject.Property(type=str)
    hidden = GObject.Property(type=bool, default=False)
    last_played = GObject.Property(type=int)
    name = GObject.Property(type=str)
    developer = GObject.Property(type=str)
    removed = GObject.Property(type=bool, default=False)
    blacklisted = GObject.Property(type=bool, default=False)
    version = GObject.Property(type=float, default=_SPEC_VERSION)

    cover = GObject.Property(type=Gdk.Paintable)

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> Self:
        """Create a game from data. Useful for loading from JSON."""
        game = cls()

        for prop in PROPERTIES:
            value = data.get(prop.name)

            if not prop.required and value is None:
                continue

            if not isinstance(value, prop.types):
                raise TypeError

            match prop.name:
                case "executable" if isinstance(value, list):
                    value = _join_executable(cast(list[Any], value))
                case name if name in _FLAGS:
                    value = bool(value)
                case "version" if value and value > _SPEC_VERSION:
                    raise TypeError
                case "version":
                    continue

            setattr(game, prop.name, value)

        return game

    def play(self) -> "subprocess.Popen[bytes]":
        """Run the executable command in a shell.

        The handle is returned so a caller can notice the command failing; the
        shell reports that by exiting, not by raising here.
        """
        command = format_executable(self.executable)
        _logger.info("Launching %s: %r", self.game_id, command)

        return subprocess.Popen(  # noqa: S602
            command,
            cwd=Path.home(),
            shell=True,
            start_new_session=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )

    def save(self):
        """Save the game's properties to disk."""
        properties = {prop.name: getattr(self, prop.name) for prop in PROPERTIES}

        GAMES_DIR.mkdir(parents=True, exist_ok=True)
        path = Path(f"{GAMES_DIR / self.game_id}.json")
        with path.open("w", encoding="utf-8") as f:
            json.dump(properties, f, indent=4, sort_keys=True)


def _join_executable(argv: list[Any]) -> str:
    """Join an argv-style executable into one shell command."""
    if not all(isinstance(arg, str) for arg in argv):
        raise TypeError

    # `play()` runs the result through a shell, so a plain join would break any
    # argument containing a space -- which is most of the reason a game was
    # stored as a list in the first place.
    return shlex.join(cast(list[str], argv))


def format_executable(executable: str) -> str:
    """Get the correct executable for the user's environment."""
    return (
        f"flatpak-spawn --host /bin/sh -c {shlex.quote(executable)}"
        if Path("/.flatpak-info").exists()
        else executable
    )
