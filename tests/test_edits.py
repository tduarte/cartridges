# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Editing a game a launcher supplied.

The user's edits are stored, and only those: a field nobody touched keeps
following the launcher, so a rename upstream still comes through. Every case
is a round trip -- edit, save, scan again as a later session would, and look at
both the game that came back and the file that was written.
"""

import time
from collections.abc import Generator
from typing import Any

from cartridges import games, sources
from cartridges.games import Game
from cartridges.sources import imported
from cartridges.ui import games as ui_games
from tests import fixtures


class _Module:
    """A launcher whose games can be changed between scans."""

    NAME = "Fake"

    def __init__(self, ident: str, *games_: Game):
        self.ID = ident
        self.games = list(games_)

    def get_games(self) -> Generator[Game]:
        """Installed games."""
        yield from self.games


def _game(name: str = "portal-2", **kwargs: Any) -> Game:
    return Game(**{
        "executable": "steam steam://rungameid/620",
        "game_id": "steam_620",
        "source": "steam",
        "name": name,
        **kwargs,
    })


def _source(module: _Module) -> sources.Source:
    source = sources.Source(module, int(time.time()))
    sources.model.append(source)
    return source


def _next_session(module: _Module) -> Game:
    """Scan as a fresh start would, reading the library back from disk."""
    games.stored.cache_clear()
    sources.model.remove_all()
    return fixtures.not_none(_source(module).get_item(0))


def _apply(game: Game, **fields: str):
    """Apply an edit the way the details page does, with every field filled in."""
    values = {
        "name": game.name,
        "developer": game.developer or "",
        "executable": game.executable,
        **fields,
    }
    ui_games.GameEditable(game=game, **values).apply()


class TestEdits(fixtures.FixtureTestCase):
    """An edit to a scanned game outlives the session it was made in."""

    def test_a_renamed_game_keeps_its_name_after_a_restart(self):
        """The bug: the scan used to put the launcher's name straight back."""
        module = _Module("steam", _game())
        _apply(fixtures.not_none(_source(module).get_item(0)), name="Portal 2")

        self.assertEqual(_next_session(module).name, "Portal 2")
        self.assertEqual(fixtures.read_game("steam_620")["edited"], ["name"])

    def test_an_edited_command_survives_a_rescan_in_the_same_session(self):
        """`win.refresh` merges onto the live game; it must not undo an edit."""
        module = _Module("steam", _game())
        source = _source(module)
        game = fixtures.not_none(source.get_item(0))
        _apply(game, executable="gamemoderun steam steam://rungameid/620")

        source.refresh()

        self.assertEqual(game.executable, "gamemoderun steam steam://rungameid/620")

    def test_a_field_nobody_edited_still_follows_the_launcher(self):
        """Only what the user changed is pinned."""
        module = _Module("steam", _game())
        _apply(fixtures.not_none(_source(module).get_item(0)), name="Portal 2")

        module.games[:] = [_game(developer="Valve")]
        game = _next_session(module)

        self.assertEqual(game.name, "Portal 2")
        self.assertEqual(game.developer, "Valve")

    def test_the_launcher_value_is_kept_current_across_a_rescan(self):
        """An edit is measured against what the launcher says now."""
        module = _Module("steam", _game())
        source = _source(module)
        game = fixtures.not_none(source.get_item(0))
        _apply(game, name="Portal 2")

        module.games[:] = [_game("Portal 2: Remastered")]
        source.refresh()

        self.assertEqual(game.name, "Portal 2")
        self.assertEqual(game.launcher["name"], "Portal 2: Remastered")

    def test_putting_the_launcher_value_back_undoes_the_edit(self):
        """And the field follows the launcher again from then on."""
        module = _Module("steam", _game())
        game = fixtures.not_none(_source(module).get_item(0))
        _apply(game, name="Portal 2")
        _apply(game, name="portal-2")

        self.assertNotIn("edited", fixtures.read_game("steam_620"))

        module.games[:] = [_game("Portal 2")]
        self.assertEqual(_next_session(module).name, "Portal 2")

    def test_an_apply_that_changed_nothing_pins_nothing(self):
        """Even with no developer: unset in the launcher, "" in the entry."""
        module = _Module("steam", _game())
        game = fixtures.not_none(_source(module).get_item(0))

        _apply(game)

        self.assertEqual(game.edited, set())
        self.assertNotIn("edited", fixtures.read_game("steam_620"))

    def test_an_unedited_game_is_stored_as_the_old_app_would_store_it(self):
        """No new key unless there is something to put in it."""
        _source(_Module("steam", _game()))

        self.assertNotIn("edited", fixtures.read_game("steam_620"))

    def test_launching_from_the_search_provider_keeps_the_edits(self):
        """`--launch` builds the game from its file and saves it again."""
        module = _Module("steam", _game(executable="true"))
        _apply(fixtures.not_none(_source(module).get_item(0)), name="Portal 2")

        Game.from_data(fixtures.read_game("steam_620")).play().wait()

        self.assertEqual(fixtures.read_game("steam_620")["edited"], ["name"])
        self.assertEqual(_next_session(module).name, "Portal 2")


class TestStoredEdits(fixtures.FixtureTestCase):
    """Reading the list back, including from files it was never meant for."""

    def test_a_file_the_old_app_saved_over_falls_back_to_the_scan(self):
        """v2.x writes back only its own keys, so the list is gone.

        That loses the edit, and nothing else: the game is still there with
        everything else the user did to it.
        """
        fixtures.write_game(
            fixtures.game_data("steam_620", "steam", "Portal 2", hidden=True)
        )

        game = _next_session(_Module("steam", _game()))

        self.assertEqual(game.name, "portal-2")
        self.assertTrue(game.hidden)

    def test_a_malformed_list_is_ignored(self):
        """Not a list, or naming something that is not editable."""
        for edited in "name", ["hidden", 3], {"name": True}:
            with self.subTest(edited=edited):
                fixtures.write_game(
                    fixtures.game_data(
                        "steam_620", "steam", "Portal 2", edited=edited, hidden=False
                    )
                )

                game = _next_session(_Module("steam", _game()))

                self.assertEqual(game.name, "portal-2")
                self.assertFalse(game.hidden)

    def test_an_edited_value_of_the_wrong_type_is_skipped(self):
        """The rest of the record still applies."""
        fixtures.write_game(
            fixtures.game_data(
                "steam_620",
                "steam",
                "Portal 2",
                developer=7,
                edited=["name", "developer"],
            )
        )

        game = _next_session(_Module("steam", _game(developer="Valve")))

        self.assertEqual(game.name, "Portal 2")
        self.assertEqual(game.developer, "Valve")

    def test_an_argv_executable_is_joined_for_a_shell(self):
        """The same conversion `from_data` makes for a v2.x list."""
        fixtures.write_game(
            fixtures.game_data(
                "steam_620",
                "steam",
                "portal-2",
                executable=["/usr/bin/env", "my game"],
                edited=["executable"],
            )
        )

        game = _next_session(_Module("steam", _game()))

        self.assertEqual(game.executable, "/usr/bin/env 'my game'")


class TestImported(fixtures.FixtureTestCase):
    """A manually added game has no launcher to differ from."""

    def test_editing_one_records_no_list(self):
        """Every field of it is the user's, edited or not."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))

        with fixtures.application():
            sources.load()
            game = fixtures.not_none(sources.get(imported.ID).get_item(0))
            _apply(game, name="Uno")

        self.assertEqual(game.launcher, {})
        self.assertEqual(fixtures.read_game("imported_0")["name"], "Uno")
        self.assertNotIn("edited", fixtures.read_game("imported_0"))
