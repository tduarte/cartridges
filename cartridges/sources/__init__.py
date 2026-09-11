# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo

# pyright: reportConstantRedefinition=false

import importlib
import logging
import os
import pkgutil
import sys
import time
from collections.abc import Generator
from functools import cache
from pathlib import Path
from typing import Final, Protocol, cast

from gi.repository import Gio, GLib, GObject

from cartridges import cover, errors, games
from cartridges.errors import FriendlyError
from cartridges.games import Game

_logger = logging.getLogger(__name__)

if Path("/.flatpak-info").exists():
    DATA = Path(os.getenv("HOST_XDG_DATA_HOME", Path.home() / ".local" / "share"))
    SYSTEM_DATA = (
        Path("/run", "host", "usr", "share"),
        Path("/run", "host", "usr", "local", "share"),
        Path("/var", "lib", "flatpak", "exports", "share"),
        DATA / "flatpak" / "exports" / "share",
    )
    CONFIG = Path(os.getenv("HOST_XDG_CONFIG_HOME", Path.home() / ".config"))
    CACHE = Path(os.getenv("HOST_XDG_CACHE_HOME", Path.home() / ".cache"))
else:
    DATA = Path(GLib.get_user_data_dir())
    SYSTEM_DATA = tuple(Path(path) for path in GLib.get_system_data_dirs())
    CONFIG = Path(GLib.get_user_config_dir())
    CACHE = Path(GLib.get_user_cache_dir())

FLATPAK = Path.home() / ".var" / "app"

PROGRAM_FILES_X86 = Path(os.getenv("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
APPDATA = Path(os.getenv("APPDATA", r"C:\Users\Default\AppData\Roaming"))
LOCAL_APPDATA = Path(
    os.getenv("CSIDL_LOCAL_APPDATA", r"C:\Users\Default\AppData\Local")
)

APPLICATION_SUPPORT = Path.home() / "Library" / "Application Support"

OPEN = (
    "open"
    if sys.platform.startswith("darwin")
    else "start"
    if sys.platform.startswith("win32")
    else "xdg-open"
)


class _SourceModule(Protocol):
    ID: Final[str]
    NAME: Final[str]

    @staticmethod
    def get_games() -> Generator[Game]:
        """Installed games."""
        ...


class Source(GObject.Object, Gio.ListModel[Game]):
    """A source of games to import."""

    __gtype_name__ = __qualname__

    id = GObject.Property(type=str)
    name = GObject.Property(type=str)
    icon_name = GObject.Property(type=str)

    _module: _SourceModule

    def __init__(self, module: _SourceModule, added: int):
        super().__init__()

        self.id, self.name, self._module = module.ID, module.NAME, module
        self.bind_property(
            "id",
            self,
            "icon-name",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _, ident: f"{ident}-symbolic",
        )

        try:
            self._games = list(self._get_games(added))
        except FriendlyError as error:
            self._games = []
            errors.queue(error)
        except OSError as error:
            # The normal path for a launcher the user does not have installed.
            # Most users are missing most of them, so this is not worth a
            # traceback, let alone an error.
            self._games = []
            _logger.debug("Source %r is not present: %r", self.id, error)
        except Exception:
            # A corrupt file raises whatever its parser feels like --
            # `sqlite3.Error`, `struct.error`, `JSONDecodeError`, `GLib.Error`,
            # `KeyError`. None of them are worth taking the whole app down for:
            # `sources.load()` runs in `do_startup`, so anything escaping here
            # means no window at all.
            self._games = []
            _logger.exception("Source %r failed to load", self.id)

    def do_get_item(self, position: int) -> Game | None:
        """Get the item at `position`."""
        try:
            return self._games[position]
        except IndexError:
            return None

    def do_get_item_type(self) -> type[Game]:
        """Get the type of the items in `self`."""
        return Game

    def do_get_n_items(self) -> int:
        """Get the number of items in `self`."""
        return len(self._games)

    def append(self, game: Game):
        """Append `game` to `self`."""
        pos = len(self._games)
        self._games.append(game)
        self.items_changed(pos, 0, 1)

    def _get_games(self, added: int) -> Generator[Game]:
        # The one place a scan and the user's own state meet. Sources stay
        # authoritative for which games exist; disk is authoritative for
        # everything the user did to them.
        stored = games.stored()

        for game in self._module.get_games():
            first_seen = game.game_id not in stored
            game.merge_stored(stored.get(game.game_id, {}))

            # A source that knows when a game was installed keeps its own
            # answer; otherwise the run that first sees it stamps now, and
            # `save()` below is what stops that answer moving every launch.
            game.added = game.added or added

            # After the merge, so a cover the user chose wins over whatever the
            # launcher shipped -- for every source, not just manually added
            # games.
            game.cover = cover.for_game(game.game_id) or game.cover

            if first_seen:
                game.save()

            yield game


def load():
    """Populate `sources.model`."""
    model.splice(0, 0, tuple(_get_sources()))


@cache
def get(ident: str) -> Source:
    """Get the source with `ident`."""
    return next(source for source in model if source.id == ident)


def _get_sources() -> Generator[Source]:
    added = int(time.time())
    for info in pkgutil.iter_modules(__path__, prefix="."):
        try:
            module = importlib.import_module(info.name, __package__)
        except Exception:
            # Source modules run code at import time; one that raises there
            # never reaches `Source.__init__` to be guarded.
            _logger.exception("Source module %r failed to import", info.name)
            continue

        yield Source(cast(_SourceModule, module), added)


model = Gio.ListStore(item_type=Source)
