# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023 Rilic
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import json
import re
import shlex
from collections.abc import Generator
from gettext import gettext as _
from hashlib import md5
from pathlib import Path

from cartridges import cover, errors
from cartridges.games import Game

from . import CONFIG, FLATPAK, resolve

ID, NAME = "retroarch", _("RetroArch")

LOCATIONS = (
    FLATPAK / "org.libretro.RetroArch" / "config" / "retroarch",
    CONFIG / "retroarch",
)

_CONFIG_FILE = "retroarch.cfg"

# RetroArch's config is `key = "value"`, one per line.
_SETTING = '{}\\s*=\\s*"(.*)"'

# A core of "DETECT" means the playlist defers to RetroArch's own guess, which
# is not something that can be put on a command line.
_NO_CORE = ("DETECT", "")

# Characters RetroArch strips from a label before using it as a thumbnail
# filename. Matching this exactly is the whole reason boxart resolves at all.
_UNSAFE_LABEL = re.compile(r"[&*/:`<>?\\|]")


def get_games() -> Generator[Game]:
    """Games from RetroArch's playlists."""
    root = _config_dir()
    config = (root / _CONFIG_FILE).read_text(encoding="utf-8")

    playlists = _setting(config, "playlist_directory", root)
    thumbnails = _setting(config, "thumbnails_directory", root)

    # A playlist whose items have no usable core is worth telling the user
    # about, but once for the playlist rather than once per game in it.
    coreless: set[str] = set()

    for playlist in playlists.glob("*.lpl"):
        try:
            data = json.loads(playlist.read_text(encoding="utf-8"))
            items = data["items"]
        except (json.JSONDecodeError, OSError, UnicodeDecodeError, KeyError):
            # One malformed playlist costs only itself.
            continue

        default_core = data.get("default_core_path", "")

        for item in items:
            core = next(
                (
                    path
                    for path in (item.get("core_path"), default_core)
                    if path not in _NO_CORE and path is not None
                ),
                None,
            )

            if core is None:
                coreless.add(playlist.stem)
                continue

            if not (rom := item.get("path")) or not (label := item.get("label")):
                continue

            yield Game(
                executable=_executable(root, core, rom),
                # The md5 of the ROM path, which is what v2.x used -- so a
                # library imported by the old app keeps its stored state here.
                game_id=f"{ID}_{md5(rom.encode()).hexdigest()}",  # noqa: S324
                source=ID,
                name=label,
                cover=cover.at_path(
                    thumbnails
                    / playlist.stem
                    / "Named_Boxarts"
                    / f"{_UNSAFE_LABEL.sub('_', label)}.png"
                ),
            )

    if coreless:
        errors.queue(
            errors.FriendlyError(
                _("No RetroArch Core Selected"),
                _("These playlists have no default core:")
                + "\n\n"
                + "\n".join(sorted(coreless))
                + "\n\n"
                + _("Games with no core selected were not imported."),
            )
        )


def _setting(config: str, key: str, root: Path) -> Path:
    """Read a directory out of `retroarch.cfg`.

    Raises `FileNotFoundError` when the key is absent, which `Source.__init__`
    reads the same way as a missing config file.
    """
    if not (match := re.search(_SETTING.format(key), config, re.IGNORECASE)):
        raise FileNotFoundError(key)

    value = match.group(1)

    # RetroArch's own convention: a leading `:` means "relative to the config
    # directory". Without this every path resolves under `/` and nothing loads.
    if value.startswith(":"):
        return root / value[1:].lstrip("/\\")

    return Path(value).expanduser()


def _executable(root: Path, core: str, rom: str) -> str:
    """Build the command that launches `rom` in `core`.

    `Game.play()` runs this through a shell, so every path is quoted here
    rather than trusted -- ROM names routinely contain spaces and brackets.
    """
    args = shlex.join(("-L", core, rom))

    return (
        f"flatpak run org.libretro.RetroArch {args}"
        if root.is_relative_to(FLATPAK)
        else f"retroarch {args}"
    )


def _config_dir() -> Path:
    return resolve(ID, LOCATIONS)
