# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Games keep the state the user gave them across restarts.

Sources stay authoritative for which games exist; disk is authoritative for
everything the user did to them. Every case here is a round trip through the
fixture tree: write files, scan, assert what came back and what got written.
"""

import time
from collections.abc import Callable, Generator
from typing import Any
from unittest import mock

from cartridges import collections, games, sources
from cartridges.games import Game
from cartridges.sources import imported
from cartridges.ui import games as ui_games
from tests import fixtures


class _Module:
    """A source module standing in for a launcher, yielding what it was given."""

    NAME = "Fake"

    def __init__(self, ident: str, *games_: Game):
        self.ID = ident
        self._games = games_

    def get_games(self) -> Generator[Game]:
        """Installed games."""
        yield from self._games


def _scan(ident: str, *games_: Game, added: int | None = None) -> list[Game]:
    """Run `games_` through the merge `Source` applies at startup."""
    source = sources.Source(_Module(ident, *games_), added or int(time.time()))
    return list(source)


def _game(**kwargs: Any) -> Game:
    return Game(**{
        "executable": "true",
        "source": "steam",
        "name": "Portal 2",
        **kwargs,
    })


class TestStored(fixtures.FixtureTestCase):
    """Reading back the files the old app wrote."""

    def test_two_imported_games_load_with_distinct_ids(self):
        """Both files are read, and an argv executable is joined for a shell."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        fixtures.write_game(
            fixtures.game_data(
                "imported_1", "imported", "Two", executable=["/usr/bin/env", "my game"]
            )
        )

        loaded = list(imported.get_games())

        self.assertEqual(
            sorted(game.game_id for game in loaded), ["imported_0", "imported_1"]
        )
        self.assertEqual(
            next(g.executable for g in loaded if g.game_id == "imported_1"),
            "/usr/bin/env 'my game'",
        )

    def test_stored_is_keyed_by_the_id_inside_the_file(self):
        """A record is found by its `game_id`, not by its file name."""
        fixtures.write_game(fixtures.game_data("steam_440", "steam", "Team Fortress 2"))

        self.assertIn("steam_440", games.stored())

    def test_an_unreadable_file_costs_only_itself(self):
        """One broken file is reported and skipped; the rest still load."""
        fixtures.write_game(fixtures.game_data("steam_440", "steam", "TF2"))
        (fixtures.games_dir() / "broken.json").write_text("{", encoding="utf-8")
        games.stored.cache_clear()

        with self.assertLogs("cartridges.games", level="WARNING"):
            self.assertEqual(list(games.stored()), ["steam_440"])


class TestSpecVersion(fixtures.FixtureTestCase):
    """What `save()` stamps, which decides whether v2.13.1 can still read it."""

    def test_a_saved_game_stays_readable_by_the_old_app(self):
        """v2.13.1 drops any game numbered above its own 1.5."""
        import json

        game = games.Game.from_data(
            fixtures.game_data("steam_440", "steam", "Team Fortress 2")
        )
        game.save()

        written = json.loads(
            (fixtures.games_dir() / "steam_440.json").read_text(encoding="utf-8")
        )

        self.assertEqual(written["version"], 1.5)

    def test_a_file_an_earlier_build_wrote_still_loads(self):
        """Those say 2.0, and re-saving brings them back down to 1.5."""
        import json

        fixtures.write_game(
            fixtures.game_data("steam_440", "steam", "TF2", version=2.0)
        )

        self.assertIn("steam_440", games.stored())

        games.Game.from_data(games.stored()["steam_440"]).save()
        written = json.loads(
            (fixtures.games_dir() / "steam_440.json").read_text(encoding="utf-8")
        )

        self.assertEqual(written["version"], 1.5)


class TestMerge(fixtures.FixtureTestCase):
    """What a scan takes from disk, and what it refuses to."""

    def test_a_stored_flag_comes_back_on_a_fresh_scan(self):
        """A game hidden in an earlier session is still hidden."""
        fixtures.write_game(
            fixtures.game_data("steam_440", "steam", "TF2", hidden=True)
        )

        (game,) = _scan("steam", _game(game_id="steam_440"))

        self.assertTrue(game.hidden)

    def test_blacklisted_round_trips(self):
        """`blacklisted` is filtered on, so it has to survive a restart."""
        fixtures.write_game(
            fixtures.game_data("steam_440", "steam", "TF2", blacklisted=True)
        )

        (game,) = _scan("steam", _game(game_id="steam_440"))

        self.assertTrue(game.blacklisted)

    def test_a_stored_name_does_not_override_the_scan(self):
        """Otherwise a game renamed in its launcher never updates here again."""
        fixtures.write_game(fixtures.game_data("steam_440", "steam", "Old Name"))

        (game,) = _scan("steam", _game(game_id="steam_440", name="New Name"))

        self.assertEqual(game.name, "New Name")

    def test_a_malformed_field_does_not_cost_the_whole_record(self):
        """Half the stored state is better than rejecting all of it."""
        fixtures.write_game(
            fixtures.game_data("steam_440", "steam", "TF2", hidden=True, added="soon")
        )

        (game,) = _scan("steam", _game(game_id="steam_440"), added=99)

        self.assertTrue(game.hidden)
        self.assertEqual(game.added, 99)


class TestAdded(fixtures.FixtureTestCase):
    """`added` is stamped once and then read back, not recomputed every launch."""

    def test_a_game_is_stored_the_first_time_it_is_seen(self):
        """The scan writes the file every later run reads its state from."""
        _scan("steam", _game(game_id="steam_440"), added=1000)

        self.assertEqual(fixtures.read_game("steam_440")["added"], 1000)

    def test_added_survives_a_later_run(self):
        """A second scan does not restamp a game it has seen before."""
        _scan("steam", _game(game_id="steam_440"), added=1000)
        games.stored.cache_clear()

        (game,) = _scan("steam", _game(game_id="steam_440"), added=2000)

        self.assertEqual(game.added, 1000)

    def test_games_first_seen_in_different_runs_differ(self):
        """Without this, "Newest" always ties and falls through to the name."""
        (first,) = _scan("steam", _game(game_id="steam_440"), added=1000)
        games.stored.cache_clear()

        (second,) = _scan("steam", _game(game_id="steam_570"), added=2000)

        self.assertNotEqual(first.added, second.added)

    def test_a_source_that_knows_when_a_game_arrived_keeps_its_answer(self):
        """A source's own `added` beats the run's timestamp."""
        (game,) = _scan("steam", _game(game_id="steam_440", added=7), added=1000)

        self.assertEqual(game.added, 7)


class TestHide(fixtures.FixtureTestCase):
    """Hiding and removing reach disk, and so does undoing them."""

    def _undo_of(
        self, action: Callable[[Game], None], game: Game
    ) -> Callable[[], None]:
        with mock.patch("cartridges.ui.games.active_window") as window:
            action(game)
            return window.return_value.send_toast.call_args.kwargs["undo"]

    def test_hiding_persists_and_undo_persists_too(self):
        """An undone hide must not come back on the next launch."""
        fixtures.write_game(fixtures.game_data("steam_440", "steam", "TF2"))
        (game,) = _scan("steam", _game(game_id="steam_440"))

        undo = self._undo_of(ui_games.hide, game)
        self.assertIs(fixtures.read_game("steam_440")["hidden"], True)

        undo()
        self.assertIs(fixtures.read_game("steam_440")["hidden"], False)

    def test_removing_persists_and_keeps_the_file(self):
        """The file stays, marked removed, so the id stays taken."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        (game,) = list(imported.get_games())

        undo = self._undo_of(ui_games.remove, game)
        self.assertIs(fixtures.read_game("imported_0")["removed"], True)

        undo()
        self.assertIs(fixtures.read_game("imported_0")["removed"], False)

    def test_a_removed_imported_game_is_not_yielded_again(self):
        """Its file is kept, but it is not a game any more."""
        fixtures.write_game(
            fixtures.game_data("imported_0", "imported", "One", removed=True)
        )

        self.assertEqual(list(imported.get_games()), [])


class TestIds(fixtures.FixtureTestCase):
    """Manually added games get an id nothing else has taken."""

    def test_a_new_id_skips_what_is_on_disk(self):
        """Every game used to be `imported_0`, because nothing wrote a file."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        fixtures.write_game(fixtures.game_data("imported_1", "imported", "Two"))

        self.assertEqual(imported.new().game_id, "imported_2")

    def test_a_removed_game_keeps_its_id_allocated(self):
        """Reusing it would make undo resurrect the wrong game."""
        fixtures.write_game(
            fixtures.game_data("imported_0", "imported", "One", removed=True)
        )

        self.assertEqual(imported.new().game_id, "imported_1")

    def test_two_new_games_in_one_session_differ(self):
        """The first has no file yet, so disk alone cannot tell them apart."""
        with fixtures.application():
            sources.load()

            first = imported.new()
            sources.get(imported.ID).append(first)
            second = imported.new()

            self.assertNotEqual(first.game_id, second.game_id)

    def test_applying_an_edit_writes_a_new_game(self):
        """A manually added game is on disk the moment it is added."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        fixtures.write_game(fixtures.game_data("imported_1", "imported", "Two"))

        with fixtures.application():
            sources.load()

            editable = ui_games.GameEditable(executable="true", name="Three")
            editable.apply()

        self.assertEqual(fixtures.read_game("imported_2")["name"], "Three")

    def test_a_separator_in_an_id_cannot_escape_the_games_directory(self):
        """Ids come from a launcher's metadata, not from anything we control."""
        Game(executable="true", game_id="steam_../escaped", source="steam").save()

        self.assertFalse((fixtures.data_dir() / "escaped.json").exists())
        self.assertTrue(any(fixtures.games_dir().glob("*.json")))


class TestPlay(fixtures.FixtureTestCase):
    """Launching a game is what makes the default sort mean anything."""

    def test_playing_stamps_and_persists_last_played(self):
        """Only Steam ever set this, so the default order never changed."""
        game = _game(game_id="steam_440")
        game.play().wait()

        self.assertGreater(game.last_played, 0)
        self.assertEqual(
            fixtures.read_game("steam_440")["last_played"], game.last_played
        )


class TestCollections(fixtures.FixtureTestCase):
    """A collection keeps every id it was given."""

    def test_an_imported_id_survives_a_round_trip(self):
        """`load()` re-saves at once, so dropping an id here forgets it."""
        collections.model.append(
            collections.Collection(
                name="Favourites", icon="star", game_ids=("imported_0",)
            )
        )
        collections.save()
        collections.model.remove_all()

        collections.load()

        self.assertIn("imported_0", collections.model[0])
