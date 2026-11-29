# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import itertools
import json
import time
from collections.abc import Generator
from gettext import gettext as _
from json import JSONDecodeError
from pathlib import Path

from cartridges import sources
from cartridges.games import GAMES_DIR, Game

ID, NAME = "imported", _("Added")

# Every property of a manually added game is the user's to begin with.
USER_OWNED = True


def get_games() -> Generator[Game]:
    """Manually added games."""
    for path in get_paths():
        try:
            with path.open(encoding="utf-8") as f:
                data = json.load(f)
        except (JSONDecodeError, UnicodeDecodeError):
            continue

        try:
            game = Game.from_data(data)
        except TypeError:
            continue

        if game.removed:
            # The file itself stays. It is what keeps the id allocated, so
            # `new()` cannot hand the same one out to a different game later.
            continue

        # No cover lookup here: `Source._get_games` applies the user's cover to
        # every source, and a manually added game has no other kind.
        yield game


def new() -> Game:
    """Create a new game for the user to manually set its properties."""
    # Disk *and* the live source. A game added earlier in this session has a
    # file only once it has been saved, so going by disk alone would hand two
    # games added before the first save the very same id -- and two games with
    # one id alias each other in every collection.
    taken = {path.stem for path in get_paths()} | _session_ids()
    number = next(i for i in itertools.count() if f"{ID}_{i}" not in taken)
    return Game(game_id=f"{ID}_{number}", source=ID, added=int(time.time()))


def _session_ids() -> set[str]:
    try:
        source = sources.get(ID)
    except StopIteration:
        # Nothing has loaded the sources yet, so there is no session to collide
        # with either.
        return set()

    return {game.game_id for game in source}


def get_paths() -> Generator[Path]:
    """Get the paths of all imported games on disk."""
    yield from GAMES_DIR.glob("imported_*.json")
