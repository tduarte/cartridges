# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Scanning again while the app is running.

`sources.load()` used to be the only scan there ever was, so a game installed
while the window was open never appeared and one uninstalled left a stored file
nothing pruned. The cases here are about what a second scan is allowed to do:
it may add and it may update, and only `prune()` may take anything away.
"""

import time
from collections.abc import Generator
from typing import Any

from cartridges import SETTINGS, sources
from cartridges.games import Game
from tests import fixtures


class _Module:
    """A source module standing in for a launcher, yielding what it is given."""

    NAME = "Fake"

    def __init__(self, ident: str, *games: Game):
        self.ID = ident
        self.games = list(games)

    def get_games(self) -> Generator[Game]:
        """Installed games."""
        yield from self.games


class _Absent:
    """A launcher that is not installed, which is most of them, for most users."""

    NAME = "Absent"

    def __init__(self, ident: str = "absent"):
        self.ID = ident

    def get_games(self) -> Generator[Game]:
        """Installed games."""
        msg = "no such launcher"
        raise FileNotFoundError(msg)


def _game(game_id: str, name: str = "One", **kwargs: Any) -> Game:
    return Game(**{
        "executable": "true",
        "source": game_id.split("_", maxsplit=1)[0],
        "game_id": game_id,
        "name": name,
        **kwargs,
    })


def _source(module: _Module | _Absent) -> sources.Source:
    """Build a source and put it where `prune()` looks for it."""
    source = sources.Source(module, int(time.time()))
    sources.model.append(source)

    return source


class TestRefresh(fixtures.FixtureTestCase):
    """A second scan adds and updates, and never replaces."""

    def test_a_game_installed_since_the_last_scan_appears(self):
        """The symptom this whole thing exists for."""
        module = _Module("steam", _game("steam_1", "One"))
        source = _source(module)

        module.games.append(_game("steam_2", "Two"))

        self.assertEqual(source.refresh(), 1)
        self.assertEqual([game.name for game in source], ["One", "Two"])

    def test_a_rescan_updates_the_object_the_user_is_holding(self):
        """Hold on to what the user is holding.

        Replacing it would hand every widget an action group for a game
        nothing points at any more.
        """
        module = _Module("steam", _game("steam_1", "One"))
        source = _source(module)
        held = fixtures.not_none(source.get_item(0))

        module.games[:] = [_game("steam_1", "One Remastered")]

        self.assertEqual(source.refresh(), 0)
        self.assertIs(source.get_item(0), held)
        self.assertEqual(held.name, "One Remastered")

    def test_a_rescan_leaves_the_user_state_alone(self):
        """The scan is authoritative for the name, disk for everything else."""
        fixtures.write_game(fixtures.game_data("steam_1", "steam", "One", hidden=True))
        source = _source(_Module("steam", _game("steam_1", "One")))

        source.refresh()

        self.assertTrue(fixtures.not_none(source.get_item(0)).hidden)

    def test_a_launcher_that_is_not_installed_never_counts_as_scanned(self):
        """`prune()` reads this, and reading it wrong empties a library."""
        source = _source(_Absent())

        self.assertFalse(source.scanned)
        self.assertEqual(source.get_n_items(), 0)

    def test_a_source_switched_off_does_not_scan(self):
        """Not even when asked directly."""
        SETTINGS.set_strv("disabled-sources", ["steam"])
        source = _source(_Module("steam", _game("steam_1")))

        self.assertEqual(source.refresh(), 0)
        self.assertEqual(source.get_n_items(), 0)


class TestPrune(fixtures.FixtureTestCase):
    """What happens to a game its launcher no longer has."""

    def test_a_game_the_scan_lost_is_marked_removed(self):
        """A flag and a save, never an unlink: the file holds the id."""
        module = _Module("steam", _game("steam_1", "One"), _game("steam_2", "Two"))
        source = _source(module)

        del module.games[1]
        source.refresh()
        gone = sources.prune()

        self.assertEqual([game.game_id for game in gone], ["steam_2"])
        self.assertTrue(fixtures.read_game("steam_2")["removed"])
        self.assertFalse(fixtures.read_game("steam_1")["removed"])

    def test_the_setting_is_honoured(self):
        """Off means the stale entry stays, which is the whole choice."""
        SETTINGS.set_boolean("remove-missing", False)
        module = _Module("steam", _game("steam_1"), _game("steam_2"))
        source = _source(module)

        del module.games[1]
        source.refresh()

        self.assertEqual(sources.prune(), [])
        self.assertFalse(fixtures.read_game("steam_2")["removed"])

    def test_a_launcher_that_did_not_scan_keeps_its_games(self):
        """Silence is not an answer. This is the case that costs a library."""
        fixtures.write_game(fixtures.game_data("absent_1", "absent", "Ghost"))
        _source(_Absent())

        self.assertEqual(sources.prune(), [])
        self.assertFalse(fixtures.read_game("absent_1")["removed"])

    def test_a_source_this_build_does_not_have_keeps_its_games(self):
        """Every `flatpak_` id in a v2.x library is one of these."""
        fixtures.write_game(fixtures.game_data("flatpak_org.x.Y", "flatpak", "Y"))
        _source(_Module("steam", _game("steam_1")))

        self.assertEqual(sources.prune(), [])
        self.assertFalse(fixtures.read_game("flatpak_org.x.Y")["removed"])

    def test_a_game_missing_while_the_app_was_closed_is_still_pruned(self):
        """It is in no model and in no scan, but it is in the search provider."""
        fixtures.write_game(fixtures.game_data("steam_9", "steam", "Uninstalled"))
        _source(_Module("steam", _game("steam_1")))

        gone = sources.prune()

        self.assertEqual([game.game_id for game in gone], ["steam_9"])
        self.assertTrue(fixtures.read_game("steam_9")["removed"])

    def test_an_already_removed_game_is_not_counted_twice(self):
        """Or the undo button would offer to restore what it never took."""
        fixtures.write_game(
            fixtures.game_data("steam_9", "steam", "Gone", removed=True)
        )
        _source(_Module("steam", _game("steam_1")))

        self.assertEqual(sources.prune(), [])
