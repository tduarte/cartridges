# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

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

from cartridges import SETTINGS, cover, errors, games, sgdb
from cartridges.errors import FriendlyError
from cartridges.games import EDITABLE, Game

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


# A module may also declare `LOCATIONS: tuple[Path, ...]` -- where the launcher
# keeps its data, most-preferred first. Declaring it is the whole of what earns
# a source a location override in preferences, and `resolve()` is how the
# module reads it back. `desktop`, which reads every applications directory at
# once, has no single location and declares none.
#
# It may also declare `USER_OWNED = True`: its games are built out of the
# user's own stored files rather than out of a launcher's, so there is no
# launcher value for an edit to differ from, and nothing to restore one to.
# `imported` is the one that does.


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
        self._user_owned: bool = getattr(module, "USER_OWNED", False)

        # Empty until a scan says otherwise: every way out of this method that
        # is not a completed scan leaves it that way.
        self._games: list[Game] = []

        # What the last completed scan had, and whether there has been one.
        # `prune()` reads both, and the false start is the whole point: a
        # launcher that is absent, switched off or merely unreadable this once
        # has no opinion about what the user owns.
        self._present: set[str] = set()
        self._scanned = False
        self.bind_property(
            "id",
            self,
            "icon-name",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _, ident: f"{ident}-symbolic",
        )

        # The row in preferences owns this, and it is a list rather than a
        # property of its own, so nothing notifies without being told to.
        SETTINGS.connect("changed::disabled-sources", lambda *_: self.notify("enabled"))

        if not self.enabled:
            # Still in the model, so preferences can list it and switch it back
            # on. Nothing scans until it is switched on again and the app is
            # restarted, or the user asks for a refresh.
            _logger.debug("Source %r is switched off", self.id)
            return

        self.refresh(added)

    @GObject.Property(type=bool, default=True)
    def enabled(self) -> bool:
        """Whether this source is scanned at all.

        Takes effect on the next launch: `sources.load()` runs once, in
        `do_startup`.
        """
        return self.id not in SETTINGS.get_strv("disabled-sources")

    @enabled.setter
    def enabled(self, value: bool):
        disabled = set(SETTINGS.get_strv("disabled-sources"))

        if value:
            disabled.discard(self.id)
        else:
            disabled.add(self.id)

        SETTINGS.set_strv("disabled-sources", sorted(disabled))

    @property
    def locations(self) -> tuple[Path, ...]:
        """Where this source looks for its data, most-preferred first.

        Empty for a source that has no single directory to point anywhere else.
        """
        return getattr(self._module, "LOCATIONS", ())

    @property
    def scanned(self) -> bool:
        """Whether a scan has completed since this source was created."""
        return self._scanned

    @property
    def present(self) -> frozenset[str]:
        """The ids the last completed scan had. Empty until one has."""
        return frozenset(self._present)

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

    def refresh(self, added: int | None = None) -> int:
        """Scan again, and add whatever the scan has that `self` does not.

        Returns how many games were added. Nothing is ever taken away here: a
        game the scan no longer has is `prune()`'s business, and it says so
        with the `removed` flag rather than by dropping the object, so the
        game the user is looking at stays the one they are looking at.
        """
        if not self.enabled:
            return 0

        try:
            scanned = list(
                self._get_games(int(time.time()) if added is None else added)
            )
        except FriendlyError as error:
            errors.queue(error)
            return 0
        except OSError as error:
            # The normal path for a launcher the user does not have installed.
            # Most users are missing most of them, so this is not worth a
            # traceback, let alone an error.
            _logger.debug("Source %r is not present: %r", self.id, error)
            return 0
        except Exception:
            # A corrupt file raises whatever its parser feels like --
            # `sqlite3.Error`, `struct.error`, `JSONDecodeError`, `GLib.Error`,
            # `KeyError`. None of them are worth taking the whole app down for:
            # the first of these runs in `do_startup`, so anything escaping
            # here means no window at all.
            _logger.exception("Source %r failed to load", self.id)
            return 0

        self._present = {game.game_id for game in scanned}
        self._scanned = True

        known = {game.game_id: game for game in self._games}
        new = 0

        for game in scanned:
            if existing := known.get(game.game_id):
                existing.merge_scanned(game)
                continue

            self.append(game)
            new += 1

        return new

    def _get_games(self, added: int) -> Generator[Game]:
        # The one place a scan and the user's own state meet. Sources stay
        # authoritative for which games exist; disk is authoritative for
        # everything the user did to them.
        stored = games.stored()

        for game in self._module.get_games():
            first_seen = game.game_id not in stored

            # Before the merge lays the user's edits over it: this is the only
            # moment the scan's own values are still on the game.
            if not self._user_owned:
                game.launcher = {name: game.get_property(name) for name in EDITABLE}

            game.merge_stored(stored.get(game.game_id, {}))

            # A source that knows when a game was installed keeps its own
            # answer; otherwise the run that first sees it stamps now, and
            # `save()` below is what stops that answer moving every launch.
            game.added = game.added or added

            # After the merge, so a cover the user chose wins over whatever the
            # launcher shipped -- for every source, not just manually added
            # games. A real file is never a stand-in, whoever put it there.
            if chosen := cover.for_game(game.game_id):
                game.cover, game.cover_is_icon = chosen, False

            # And after that, because whether to go looking for art at all
            # depends on whether the game ended up with any. Asynchronous, and
            # entirely outside the scan: nothing it does can change which games
            # exist, only what one of them looks like a moment later.
            sgdb.update_async(game)

            if first_seen:
                game.save()

            yield game


def load():
    """Populate `sources.model`."""
    model.splice(0, 0, tuple(_get_sources()))


def refresh() -> tuple[int, list[Game]]:
    """Scan every source again.

    Returns how many games appeared and which ones went missing. Pruning lives
    here rather than in `load()` on purpose: it is the one thing a scan does
    that the user cannot undo by hand, so it only ever runs where there is a
    window to say so in and a toast to take it back from.
    """
    added = int(time.time())

    # Summed before pruning, so that a game which both appeared and went
    # missing in the same pass is counted once in each rather than in neither.
    appeared = sum(source.refresh(added) for source in model)

    return appeared, prune()


def prune() -> list[Game]:
    """Mark the games their source no longer has as removed.

    A flag and a save rather than an unlink, which is what v2.x did too: the
    file is what keeps an id allocated, `ui/games.py:filter_` already drops
    removed games, and a game that comes back is then the same game rather
    than a new one that lost everything the user had done to it.

    Works from what is stored rather than from what is in the model, because
    a game uninstalled while the app was closed is in neither this session's
    scan nor its model -- but it is in `search-provider/`'s results, which
    reads the same directory and knows nothing about any of this.
    """
    if not SETTINGS.get_boolean("remove-missing"):
        return []

    scanned = {source.id: source.present for source in model if source.scanned}
    live = {game.game_id: game for source in model for game in source}
    gone: list[Game] = []

    # A snapshot: `save()` writes back into the same dict.
    for game_id, data in list(games.stored().items()):
        present = scanned.get(data.get("source"))

        # Silence is not an answer. A source that has not completed a scan --
        # switched off, not installed, unreadable exactly this once, or simply
        # not a source this build has at all, which is every `flatpak_` id a
        # v2.x library holds -- is no evidence the user stopped owning it.
        if present is None or game_id in present:
            continue

        if (game := live.get(game_id)) is None:
            try:
                game = Game.from_data(data)
            except TypeError:
                # Not a record this build can read, so not one it should be
                # rewriting either.
                continue

        if game.removed:
            continue

        _logger.debug("Removing missing game %s (%s)", game.name, game.game_id)
        game.removed = True
        game.save()
        gone.append(game)

    return gone


@cache
def get(ident: str) -> Source:
    """Get the source with `ident`."""
    return next(source for source in model if source.id == ident)


def resolve(ident: str, candidates: tuple[Path, ...]) -> Path:
    """Find the directory source `ident` reads from.

    Where the user pointed it if they pointed it anywhere, and otherwise the
    first of `candidates` that exists. Raises `FileNotFoundError` if neither --
    which `Source.__init__` reads as a launcher that is not installed.
    """
    if override := location(ident):
        # An override that has gone missing is not a reason to quietly go back
        # to guessing: the user said where this lives, and a source that
        # silently reads somewhere else instead is worse than one that is empty.
        if not override.is_dir():
            raise FileNotFoundError(override)

        return override

    for path in candidates:
        if path.is_dir():
            return path

    raise FileNotFoundError


def location(ident: str) -> Path | None:
    """Where the user pointed source `ident`, if they pointed it anywhere."""
    override = _locations().get(ident)
    return Path(override).expanduser() if override else None


def set_location(ident: str, path: Path | None):
    """Point source `ident` at `path`, or back at wherever it finds itself."""
    locations = _locations()

    if path:
        locations[ident] = str(path)
    else:
        locations.pop(ident, None)

    SETTINGS.set_value("source-locations", GLib.Variant("a{ss}", locations))


def _locations() -> dict[str, str]:
    return cast(dict[str, str], SETTINGS.get_value("source-locations").unpack())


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
