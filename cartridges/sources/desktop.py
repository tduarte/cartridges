# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023-2026 kramo
# SPDX-FileCopyrightText: Copyright 2026 Jamie Gravendeel

import functools
import itertools
import shlex
import subprocess
from collections.abc import Generator
from contextlib import suppress
from gettext import gettext as _
from pathlib import Path

from gi.repository import Gdk, GLib, Gtk

from cartridges import cover, games
from cartridges.games import Game

from . import DATA, SYSTEM_DATA

ID, NAME = "desktop", _("Desktop")

_DATA_PATHS = (DATA, *SYSTEM_DATA)
_ICON_PATHS = tuple(path / "icons" for path in _DATA_PATHS)
_APPLICATION_PATHS = tuple(path / "applications" for path in _DATA_PATHS)

# Every id this app has ever shipped under, because the one it replaces is
# usually still installed beside it and its launcher is not a game.
_FILE_BLACKLIST = (
    "co.tduarte.Cartridges.*",
    "page.kramo.Cartridges.*",
    "hu.kramo.Cartridges.*",
    "net.lutris.*",
)
# Matched anywhere in `Exec`, not just at the start: a launcher shortcut names
# the launcher first and the game second -- Steam writes
# `steam steam://rungameid/440` -- so a prefix test never fires and the game is
# imported twice, once from its own source and once from this one.
_EXECUTABLE_BLACKLIST = (
    "steam://rungameid/",
    "heroic://launch/",
    "bottles-cli ",
    "waydroid app launch ",
)
_FLATPAK_ID_BLACKLIST = frozenset((
    "co.tduarte.Cartridges",
    "co.tduarte.Cartridges.Devel",
    "hu.kramo.Cartridges",
    "hu.kramo.Cartridges.Devel",
    "page.kramo.Cartridges",
    "page.kramo.Cartridges.Devel",
    "com.heroicgameslauncher.hgl",
    "com.usebottles.bottles",
    "com.valvesoftware.Steam",
    "io.itch.itch",
    "net.lutris.Lutris",
    "org.libretro.RetroArch",
))

_HIDDEN_KEYS = "NoDisplay", "Hidden"

_ICON_FALLBACK = "application-x-executable"


def _desktop_paths() -> tuple[Path, ...]:
    # Not a module-level constant: `get_user_special_dir` returns None when the
    # user has no desktop directory, and `Path(None)` raised at import time --
    # before `Source.__init__` exists to catch it, so it took the app down.
    desktop = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)
    return (*((Path(desktop),) if desktop else ()), *_APPLICATION_PATHS)


def get_games() -> Generator[Game]:
    """Installed desktop entries."""
    seen = set()
    paths = itertools.chain.from_iterable(p.glob("*.desktop") for p in _desktop_paths())
    for path in paths:
        if path.name in seen or any(path.match(pattern) for pattern in _FILE_BLACKLIST):
            continue

        try:
            game = _game_from(path)
        except (GLib.Error, ValueError):
            continue

        yield game
        seen.add(path.name)


def _game_from(path: Path) -> Game:
    file = GLib.KeyFile()
    file.load_from_file(str(path), GLib.KeyFileFlags.NONE)

    if "Game" not in file.get_string_list("Desktop Entry", "Categories"):
        raise ValueError

    for key in _HIDDEN_KEYS:
        with suppress(GLib.Error):
            if file.get_boolean("Desktop Entry", key):
                raise ValueError

    exe = file.get_string("Desktop Entry", "Exec")
    if any(cmd in exe for cmd in _EXECUTABLE_BLACKLIST):
        raise ValueError

    with suppress(GLib.Error):
        if file.get_string("Desktop Entry", "X-Flatpak") in _FLATPAK_ID_BLACKLIST:
            raise ValueError

        if not _try_exec(file.get_string("Desktop Entry", "TryExec")):
            raise ValueError

    try:
        icon_name = file.get_string("Desktop Entry", "Icon")
    except GLib.Error:
        icon_name = _ICON_FALLBACK

    icon = _icon_theme().lookup_icon(
        icon_name,
        fallbacks=(_ICON_FALLBACK,),
        size=cover.ICON_SIZE,
        scale=1,
        direction=Gtk.TextDirection.NONE,
        flags=Gtk.IconLookupFlags.NONE,
    )

    try:
        real_path = Path("/", path.relative_to("/run/host"))
    except ValueError:
        real_path = path

    art = _cover_from(icon)

    return Game(
        executable=f"gio launch {shlex.quote(str(real_path))}",
        game_id=f"{ID}_{path.stem}",
        source=ID,
        name=file.get_string("Desktop Entry", "Name"),
        cover=art,
        # A `.desktop` entry has an icon, not cover art, so what is above is a
        # stand-in this app drew. Saying so is what lets `sgdb.wanted()` treat
        # the game as having no artwork without reaching over a Steam capsule.
        cover_is_icon=art is not None,
    )


def _cover_from(icon: Gtk.IconPaintable) -> Gdk.Paintable | None:
    # The theme resolves a name to a file; the cover is built from that file
    # rather than from the paintable, because turning a paintable back into
    # pixels needs a renderer and a source has no display to borrow one from.
    file = icon.get_file()
    if not (file and (path := file.get_path())):
        return None

    return cover.from_icon(path)


def _try_exec(executable: str) -> bool:
    try:
        subprocess.run(  # noqa: S603
            shlex.split(games.format_executable(f"which {executable}")),
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError:
        return False
    else:
        return True


@functools.cache
def _icon_theme() -> Gtk.IconTheme:
    icon_theme = Gtk.IconTheme()
    search_path = icon_theme.props.search_path or []
    search_path += [str(path) for path in _ICON_PATHS if path not in search_path]
    icon_theme.props.search_path = search_path
    return icon_theme
