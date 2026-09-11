# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""The two operations in preferences that take a library away.

One is undoable and the other is not, which is the whole distinction the
dialog is built around: `remove_all()` sets the same soft flag every other
removal in the app sets, and `reset()` deletes the directories. Everything
here runs against the fixture tree, which is the only place either is safe.
"""

import time
from collections.abc import Generator
from pathlib import Path

from gi.repository import GLib

from cartridges import DATA_DIR, SETTINGS, STATE_SETTINGS, collections, sources
from cartridges.games import Game
from cartridges.ui import games as ui_games
from cartridges.ui import preferences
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


def _game(game_id: str, **kwargs: object) -> Game:
    return Game(**{
        "executable": "true",
        "source": game_id.split("_", maxsplit=1)[0],
        "game_id": game_id,
        "name": game_id,
        **kwargs,
    })


def _source(*games: Game) -> sources.Source:
    source = sources.Source(_Module("steam", *games), int(time.time()))
    sources.model.append(source)

    return source


class TestRemoveAll(fixtures.FixtureTestCase):
    """Taking every game away, and putting them back."""

    def test_every_game_is_marked_removed_and_saved(self):
        """A flag and a save, the same pair every other removal writes."""
        source = _source(_game("steam_1"), _game("steam_2"))

        gone = ui_games.remove_all()

        self.assertEqual({game.game_id for game in gone}, {"steam_1", "steam_2"})
        self.assertTrue(all(game.removed for game in source))
        self.assertTrue(fixtures.read_game("steam_1")["removed"])
        self.assertTrue(fixtures.read_game("steam_2")["removed"])

    def test_a_hidden_game_goes_too(self):
        """It is still one of theirs; leaving it would make "all" a lie."""
        fixtures.write_game(
            fixtures.game_data("steam_1", "steam", "Hidden", hidden=True)
        )
        _source(_game("steam_1"))

        self.assertEqual(len(ui_games.remove_all()), 1)
        self.assertTrue(fixtures.read_game("steam_1")["removed"])

    def test_an_already_removed_game_is_not_offered_back(self):
        """Or Undo would restore something this never took."""
        fixtures.write_game(
            fixtures.game_data("steam_1", "steam", "Gone", removed=True)
        )
        _source(_game("steam_1"), _game("steam_2"))

        gone = ui_games.remove_all()

        self.assertEqual([game.game_id for game in gone], ["steam_2"])

    def test_undo_puts_them_back_on_disk_too(self):
        """A flag flipped only in memory comes straight back next launch."""
        _source(_game("steam_1"), _game("steam_2"))

        ui_games.restore(ui_games.remove_all())

        self.assertFalse(fixtures.read_game("steam_1")["removed"])
        self.assertFalse(fixtures.read_game("steam_2")["removed"])


class TestReset(fixtures.FixtureTestCase):
    """Starting over, which is the one thing here that is not undoable."""

    def test_the_stored_library_is_deleted(self):
        """Games and covers both: the whole directory goes."""
        fixtures.write_game(fixtures.game_data("steam_1", "steam", "One"))
        fixtures.image(fixtures.covers_dir() / "steam_1.tiff")

        preferences.reset()

        self.assertFalse(DATA_DIR.exists())

    def test_the_settings_go_back_to_their_defaults(self):
        """Both schemas, and not just the keys this app happens to write."""
        SETTINGS.set_strv("disabled-sources", ["steam"])
        SETTINGS.set_boolean("auto-import", False)
        STATE_SETTINGS.set_string("sort-mode", "a-z")

        preferences.reset()

        self.assertEqual(SETTINGS.get_strv("disabled-sources"), [])
        self.assertTrue(SETTINGS.get_boolean("auto-import"))
        self.assertEqual(STATE_SETTINGS.get_string("sort-mode"), "last_played")

    def test_the_collections_go_with_them(self):
        """They live in a settings key rather than in `DATA_DIR`."""
        collections.model.append(
            collections.Collection(name="Backlog", icon="star", game_ids=("steam_1",))
        )
        collections.save()

        preferences.reset()
        collections.model.remove_all()
        collections.load()

        self.assertEqual(len(collections.model), 0)

    def test_a_library_that_was_never_there_is_not_an_error(self):
        """Nothing to delete is the state reset is trying to reach."""
        preferences.reset()
        preferences.reset()

        self.assertFalse(DATA_DIR.exists())

    def test_every_directory_it_names_is_one_of_ours(self):
        """The guard on a function whose whole job is `rmtree`.

        `DATA_DIR` is not keyed by app id -- the library is deliberately the
        one v2.x wrote -- so a typo here takes something that is not the app's
        with it.
        """
        bases = {
            Path(GLib.get_user_data_dir()),
            Path(GLib.get_user_config_dir()),
            Path(GLib.get_user_cache_dir()),
        }

        for directory in preferences._OURS:  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            self.assertEqual(directory.name, "cartridges")
            self.assertIn(directory.parent, bases)
            self.assertNotIn(directory, bases)
            self.assertNotEqual(directory, Path.home())
