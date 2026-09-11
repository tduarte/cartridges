# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023 Geoffrey Coulaud
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

from collections.abc import Generator
from gettext import gettext as _
from pathlib import Path

from gi.repository import Gdk

from cartridges import cover
from cartridges.games import Game

from . import DATA, FLATPAK, OPEN, resolve

# Everything `yaml.dump` can put in one of these files. Naming it is worth more
# than `Any`: every read below has to check what it got, and the checker can
# only help with that if the parser says what it may return.
type _Value = str | int | float | bool | dict[str, _Value] | list[_Value] | None

ID, NAME = "bottles", _("Bottles")

LOCATIONS = (
    FLATPAK / "com.usebottles.bottles" / "data" / "bottles",
    DATA / "bottles",
)

_LIBRARY = "library.yml"
_DATA = "data.yml"


def get_games() -> Generator[Game]:
    """Games added to the Bottles library."""
    root = _data_dir()
    library = _load(root / _LIBRARY)
    bottles = _bottles_dir(root)

    for entry in library.values():
        if not isinstance(entry, dict):
            continue

        name = entry.get("name")
        bottle = entry.get("bottle")

        if not name or not isinstance(bottle, dict) or not bottle.get("name"):
            continue

        yield Game(
            # The URL form rather than `bottles-cli`, which is not on this
            # app's PATH when either side is a Flatpak. `sources/desktop.py`
            # blacklists `bottles-cli ` so the entries Bottles writes are not
            # imported twice, whichever form is used here.
            executable=f'{OPEN} bottles:run/"{bottle["name"]}"/"{name}"',
            game_id=f"{ID}_{entry.get('id', name)}",
            source=ID,
            name=name,
            cover=_get_cover(bottles, bottle.get("path"), entry.get("thumbnail")),
        )


def _get_cover(bottles: Path, path: _Value, thumbnail: _Value) -> Gdk.Paintable | None:
    """Load the grid image Bottles stored for a game, if it has one."""
    if not isinstance(thumbnail, str) or not isinstance(path, str):
        return None

    # Stored as `grid:<filename>` -- the prefix names the kind of art, and
    # only the part after it is a file.
    _, _, name = thumbnail.partition(":")

    return cover.at_path(bottles / path / "grids" / name) if name else None


def _bottles_dir(root: Path) -> Path:
    """Find where the bottles themselves live.

    Wherever the user moved them, and otherwise beside the library. Note that
    a custom path picked through Bottles' file chooser is not necessarily
    readable from this app's sandbox, which is a limitation, not a bug.
    """
    custom = _load(root / _DATA).get("custom_bottles_path")

    return Path(custom) if isinstance(custom, str) and custom else root / "bottles"


def _load(path: Path) -> dict[str, _Value]:
    """Read one of Bottles' YAML files.

    Hand-parsed rather than pulled in with PyYAML: these files are written by
    `yaml.dump` with default settings and never edited by hand, so they are a
    strict subset -- block mappings, block sequences, and plain or
    single-quoted scalars. Anything outside that subset is not something
    Bottles can produce, and is skipped rather than guessed at.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}

    parsed, _ = _mapping(lines, 0, 0)

    return parsed


def _mapping(
    lines: list[str], start: int, indent: int
) -> tuple[dict[str, _Value], int]:
    """Parse the block mapping at `indent`, returning it and where it ended."""
    out: dict[str, _Value] = {}
    i = start

    while i < len(lines):
        line = lines[i]

        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue

        depth = len(line) - len(line.lstrip(" "))

        if depth < indent:
            break

        key, sep, value = line.strip().partition(":")

        if not sep:
            # Not a mapping entry -- a sequence item belonging to a key this
            # parser already stepped past, or something unrecognised.
            i += 1
            continue

        out[key.strip()], i = _value(lines, i + 1, depth, value.strip())

    return out, i


def _value(
    lines: list[str], start: int, indent: int, inline: str
) -> tuple[_Value, int]:
    """Resolve one key's value: inline, or the block indented beneath it."""
    if inline and inline != "{}":
        return _scalar(inline), start

    if inline == "{}" or start >= len(lines):
        return {}, start

    # Look ahead for a block. Blank lines never end one.
    nxt = next(
        (line for line in lines[start:] if line.strip()),
        None,
    )

    if nxt is None:
        return {}, start

    depth = len(nxt) - len(nxt.lstrip(" "))

    # A block sequence may sit at its key's own indentation -- that is what
    # `yaml.dump` writes, and requiring it to be deeper loses every list.
    if nxt.lstrip().startswith("- ") and depth >= indent:
        return _sequence(lines, start, depth)

    if depth <= indent:
        return {}, start

    return _mapping(lines, start, depth)


def _sequence(lines: list[str], start: int, indent: int) -> tuple[list[_Value], int]:
    """Parse the block sequence at `indent`, returning it and where it ended."""
    out: list[_Value] = []
    i = start

    while i < len(lines):
        line = lines[i]

        if not line.strip():
            i += 1
            continue

        depth = len(line) - len(line.lstrip(" "))
        stripped = line.lstrip()

        if depth < indent or not stripped.startswith("- "):
            break

        out.append(_scalar(stripped[2:].strip()))
        i += 1

    return out, i


def _scalar(raw: str) -> _Value:
    """Convert a plain or quoted YAML scalar to a Python value."""
    for quote in ("'", '"'):
        if raw.startswith(quote) and raw.endswith(quote) and len(raw) > len(quote):
            return raw[1:-1].replace(quote * 2, quote)

    match raw:
        case "true" | "True":
            return True
        case "false" | "False":
            return False
        case "null" | "~" | "":
            return None
        case "{}":
            return {}
        case "[]":
            return []

    for number in (int, float):
        try:
            return number(raw)
        except ValueError:
            continue

    # Anything else is a plain string, including the ones that merely look
    # numeric -- a resolution like `1280x720` has to survive intact.
    return raw


def _data_dir() -> Path:
    return resolve(ID, LOCATIONS)
