# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

from collections.abc import Generator
from gettext import gettext as _

from gi.repository import Gdk, GLib

from cartridges import cover
from cartridges.games import Game

from . import DATA

_BLACKLIST = frozenset((
    "com.android.calculator2",
    "com.android.deskclock",
    "com.android.documentsui",
    "com.android.gallery3d",
    "com.android.settings",
    "com.android.vending",
    "com.google.android.apps.messaging",
    "com.google.android.apps.restore",
    "com.google.android.apps.safetyhub",
    "com.google.android.contacts",
    "com.google.android.googlequicksearchbox",
    "org.lineageos.aperture",
    "org.lineageos.eleven",
    "org.lineageos.etar",
    "org.lineageos.jelly",
    "org.lineageos.recorder",
))

ID, NAME = "waydroid", _("Waydroid")

_LAUNCH_PREFIX = "waydroid app launch "


def get_games() -> Generator[Game]:
    """Installed games from Waydroid."""
    for path in (DATA / "applications").glob("waydroid*.desktop"):
        file = GLib.KeyFile()

        try:
            file.load_from_file(str(path), GLib.KeyFileFlags.NONE)
            executable = file.get_string("Desktop Entry", "Exec")
            name = file.get_string("Desktop Entry", "Name")
        except GLib.Error:
            # One unreadable or malformed entry must not end the whole scan.
            continue

        if (apk_id := executable.removeprefix(_LAUNCH_PREFIX)) in _BLACKLIST:
            continue

        art = _get_cover(apk_id)

        yield Game(
            executable=executable,
            # `[source]_[id]` like every other module: a bare APK id would alias
            # across sources in `Collection.__contains__`.
            game_id=f"{ID}_{apk_id}",
            source=ID,
            name=name,
            cover=art,
            # An Android launcher icon, same as `sources/desktop.py`: a
            # stand-in rather than artwork, and said so for the same reason.
            cover_is_icon=art is not None,
        )


def _get_cover(apk_id: str) -> Gdk.Paintable | None:
    return cover.from_icon(DATA / "waydroid" / "data" / "icons" / f"{apk_id}.png")
