# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import json
import logging
import os
import shlex
import subprocess
import time
from functools import cache
from json import JSONDecodeError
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


# The widened types are what a real v2.13.1 library turns out to hold: `hidden`
# appears as both a JSON boolean and a bare `0`/`1` in the same directory, and
# `developer` is frequently `null` (handled by the not-required skip below, not
# here). `version` also accepts `int` defensively -- every file observed so far
# writes the float `1.5`, but a `2` would be the same spec and is not worth
# dropping a game over.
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

# The properties a stored file is authoritative for: state the user produced by
# using the app, which no amount of re-scanning a launcher can recover.
_USER_STATE = ("added", "hidden", "removed", "blacklisted", "last_played")

# The mirror of it: what a scan is authoritative for, and so what a re-scan is
# allowed to change. `cover` rides along despite never being stored, because
# `Source._get_games` has already let a user's own cover win over whatever the
# launcher supplied by the time one of these is handed over.
_SCANNED = (
    *(prop.name for prop in PROPERTIES if prop.editable),
    "cover",
    "cover_is_icon",
)

_BY_NAME = {prop.name: prop for prop in PROPERTIES}

EDITABLE = tuple(prop.name for prop in PROPERTIES if prop.editable)

# Which of `EDITABLE` the user changed on a game a launcher supplied, stored
# next to the v2.x keys rather than in `PROPERTIES`, because it is not one of
# them. Every stored file holds a `name`, edited or not -- v2.x wrote every
# property on every save -- so the presence of a value says nothing about who
# chose it, and treating each one as an edit would stop a launcher's rename
# ever reaching a library that had once been saved. v2.13.1 reads past a key it
# does not know but writes back only its own, so a game it saves loses this
# list, and with it the edits: the scan's values win again, exactly as they
# did for every edit before the list existed. Nothing is lost beyond that.
_EDITED = "edited"

# What `save()` stamps, and it is deliberately the *oldest* format this can
# write rather than the newest it can read. v2.13.1 -- still installed alongside
# this app for most people upgrading -- declares `SPEC_VERSION = 1.5` and drops
# any game numbered above its own, so writing 2.0 would make every game this
# app touches vanish from the old one. The two specs have the identical key set,
# so writing 1.5 gives up nothing.
_SPEC_VERSION = 1.5

# What `from_data()` accepts, which has to stay at 2.0: earlier builds of this
# app stamped that, and lowering the ceiling alone would reject their files --
# silently, because `sources/imported.py` reads a `TypeError` here as "not a
# game" and skips the record.
_SPEC_READ_MAX = 2.0

# Only the separators: every other character stays as v2.x wrote it, so its
# files are still found by name.
_UNSAFE = str.maketrans({"/": "_", "\\": "_"})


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

    # Whether that cover is a stand-in this app drew rather than artwork
    # somebody made. `sources/desktop.py` and `sources/waydroid.py` have only
    # an app icon to work with, and `cover.from_icon` puts it on a colour wash
    # so the grid has something square to show. Never stored: it says where the
    # cover in memory came from, and the next scan works that out again.
    cover_is_icon = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        # What the game's launcher says each editable property is, captured by
        # `Source._get_games` before the user's edits are laid over the scan.
        # Empty for a game no launcher supplied -- a manually added one is the
        # user's from the first keystroke, so there is nothing to edit it away
        # from -- and `edit()` only records an edit when there is.
        self.launcher: dict[str, str | None] = {}

        # Which of them the user changed. Never a property whose value merely
        # matches: `edit()` drops a name from here as soon as the value is put
        # back the way the launcher has it.
        self.edited: set[str] = set()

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
                case "version" if value and value > _SPEC_READ_MAX:
                    raise TypeError
                case "version":
                    continue

            setattr(game, prop.name, value)

        # The values are already the edited ones -- they are what the file
        # holds -- but the list still has to come along, or the first `save()`
        # of a game built this way would write it out without one. `--launch`
        # does exactly that, by recording when the game was played.
        game.edited = _edited(data)

        return game

    def merge_stored(self, data: dict[str, Any]):
        """Apply the user-owned state in `data` to `self`.

        That state is when the game was added, whether it is hidden, removed
        or blacklisted, when it was last played -- and whichever of `name`,
        `developer` and `executable` the user edited, as listed under
        `_EDITED`. An editable property nobody edited is left as the scan has
        it, so a game renamed in its launcher is renamed here too. Manually
        added games never have the list, because `sources/imported.py` builds
        them out of these same files to begin with.

        A field that is missing or the wrong type is skipped rather than
        rejecting the whole record: half the stored state is still better than
        none of it.
        """
        for name in _USER_STATE:
            value = data.get(name)

            if value is None or not isinstance(value, _BY_NAME[name].types):
                continue

            setattr(self, name, bool(value) if name in _FLAGS else value)

        for name in _edited(data):
            value = data.get(name)
            if not isinstance(value, _BY_NAME[name].types):
                continue

            if isinstance(value, list):
                try:
                    value = _join_executable(cast(list[Any], value))
                except TypeError:
                    continue

            setattr(self, name, value)
            self.edited.add(name)

    def edit(self, name: str, value: str):
        """Set editable property `name` to `value`, as the user asked.

        Recorded as an edit only for a game a launcher supplied, and only while
        `value` differs from what that launcher says: typing the launcher's
        value back is how an edit is undone, and the property then follows the
        launcher again.
        """
        setattr(self, name, value)

        if name not in self.launcher:
            return

        # A launcher that names no developer leaves the property unset, while
        # the entry it was edited in can only ever say "". Those are the same
        # answer, and an Apply that changed nothing must not pin anything.
        if value == (self.launcher[name] or ""):
            self.edited.discard(name)
        else:
            self.edited.add(name)

    def merge_scanned(self, game: "Game"):
        """Apply what a fresh scan says about `self`.

        The mirror of `merge_stored`, and the reason a re-scan updates the
        game the user is already looking at instead of replacing the object
        underneath them -- which would hand every widget holding it an action
        group that no longer belongs to anything.

        A property the user edited keeps the edit. What the launcher now says
        about it is still taken, so the edit is measured against the launcher's
        current value rather than the one it had when the session started.
        """
        self.launcher = dict(game.launcher)

        for name in _SCANNED:
            if name not in self.edited:
                setattr(self, name, game.get_property(name))

    def play(self) -> "subprocess.Popen[bytes]":
        """Run the executable command in a shell.

        The handle is returned so a caller can notice the command failing; the
        shell reports that by exiting, not by raising here.
        """
        command = format_executable(self.executable)
        _logger.info("Launching %s: %r", self.game_id, command)

        process = subprocess.Popen(  # noqa: S602
            command,
            cwd=Path.home(),
            shell=True,
            start_new_session=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )

        # `last_played` is the default sort, and until now only Steam ever set
        # it -- so the library's default order never changed no matter how much
        # anything was played.
        self.last_played = int(time.time())
        self.save()

        return process

    def save(self):
        """Store the game's properties on disk.

        A write failure is logged rather than raised. No caller can do anything
        useful about an unwritable data directory, and every one of them is
        either a user action that has already happened or a startup scan that
        has to carry on regardless.
        """
        properties: dict[str, Any] = {
            prop.name: getattr(self, prop.name) for prop in PROPERTIES
        }

        # Only when there is something in it, so an unedited game's file is
        # byte for byte what v2.x would have written.
        if self.edited:
            properties[_EDITED] = sorted(self.edited)

        try:
            GAMES_DIR.mkdir(parents=True, exist_ok=True)
            with _path(self.game_id).open("w", encoding="utf-8") as f:
                json.dump(properties, f, indent=4, sort_keys=True)
        except OSError:
            _logger.exception("Could not store %s", self.game_id)
            return

        stored()[self.game_id] = properties


def _edited(data: dict[str, Any]) -> set[str]:
    """Get which editable properties `data` lists as edited."""
    edited = data.get(_EDITED)

    if not isinstance(edited, list):
        return set()

    return {name for name in cast(list[Any], edited) if name in EDITABLE}


@cache
def stored() -> dict[str, dict[str, Any]]:
    """Get every stored game's data, keyed by `game_id`.

    Read from disk once. `Source._get_games` is the only consumer, and `save()`
    keeps the result current for the rest of the session.
    """
    data: dict[str, dict[str, Any]] = {}

    for path in GAMES_DIR.glob("*.json"):
        try:
            with path.open(encoding="utf-8") as f:
                game = json.load(f)
        except (OSError, JSONDecodeError, UnicodeDecodeError):
            # One unreadable file must not cost every other game its state.
            _logger.warning("Ignoring unreadable %s", path.name)
            continue

        # Keyed by the id inside the file, not the file name: `_path` may have
        # had to change the name, and the id is what a scan will look up.
        if isinstance(game, dict) and isinstance(ident := game.get("game_id"), str):
            data[ident] = cast(dict[str, Any], game)

    return data


def file_stem(game_id: str) -> str:
    """Get the file name a game with `game_id` is stored under, without a suffix."""
    # A `game_id` is built out of a launcher's own metadata, so it is not
    # guaranteed to be a usable file name -- a `/` in one would write outside the
    # directory entirely, and a lone `..` would name the directory itself.
    # `cover.py` derives its names the same way, for the same reason.
    return game_id.translate(_UNSAFE).lstrip(".")


def _path(game_id: str) -> Path:
    return GAMES_DIR / f"{file_stem(game_id)}.json"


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
