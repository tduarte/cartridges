# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Baseline checks that the harness itself works.

If these fail, no other test in the suite can be trusted: they assert that the
app is importable from the installed prefix, that its resources are registered,
and — most importantly — that the data layer is pointed at throwaway fixture
directories rather than the user's real library.
"""

import unittest
from pathlib import Path

from gi.repository import Gio

from tests import fixtures


class TestHarness(fixtures.FixtureTestCase):
    """The isolation the rest of the suite depends on."""

    def test_data_dir_is_redirected(self):
        """`DATA_DIR` follows `XDG_DATA_HOME`, not the real home directory."""
        from cartridges import DATA_DIR

        self.assertEqual(DATA_DIR, fixtures.data_dir())
        self.assertNotEqual(DATA_DIR, Path.home() / ".local" / "share" / "cartridges")

    def test_settings_round_trip(self):
        """Settings are writable, and `guard_environment` pins them to memory."""
        from cartridges import STATE_SETTINGS

        original = STATE_SETTINGS.get_string("sort-mode")
        self.addCleanup(STATE_SETTINGS.set_string, "sort-mode", original)

        self.assertTrue(STATE_SETTINGS.set_string("sort-mode", "a-z"))
        self.assertEqual(STATE_SETTINGS.get_string("sort-mode"), "a-z")

    def test_resources_are_registered(self):
        """The GResource bundles installed next to the package are loaded."""
        import cartridges  # noqa: F401
        from cartridges.config import PREFIX

        self.assertTrue(
            Gio.resources_get_info(f"{PREFIX}/style.css", Gio.ResourceLookupFlags.NONE)
        )

    def test_application_context_manager(self):
        """A default `Gio.Application` exists for source modules that expect one."""
        with fixtures.application() as app:
            self.assertIs(Gio.Application.get_default(), app)
            self.assertTrue(hasattr(app, "create_asyncio_task"))


class TestGameRoundTrip(fixtures.FixtureTestCase):
    """`Game` reads and writes the v2.x on-disk format."""

    def test_from_data_minimal(self):
        """A minimal dict yields a game with the expected properties."""
        from cartridges.games import Game

        game = Game.from_data({
            "executable": "true",
            "game_id": "imported_0",
            "source": "imported",
            "name": "Test Game",
        })

        self.assertEqual(game.game_id, "imported_0")
        self.assertEqual(game.source, "imported")
        self.assertEqual(game.name, "Test Game")
        self.assertEqual(game.executable, "true")
        self.assertFalse(game.hidden)

    def test_from_data_rejects_missing_required(self):
        """A dict missing a required key is rejected."""
        from cartridges.games import Game

        with self.assertRaises(TypeError):
            Game.from_data({"game_id": "imported_0", "source": "imported"})

    def test_from_data_rejects_newer_spec(self):
        """A file written by a future version is rejected rather than guessed at."""
        from cartridges.games import Game

        with self.assertRaises(TypeError):
            Game.from_data(
                fixtures.game_data("imported_0", "imported", "Test Game", version=99.0)
            )

    def test_save_writes_to_the_fixture_tree(self):
        """`Game.save()` lands in the fixture games directory."""
        from cartridges.games import Game

        data = fixtures.game_data("imported_0", "imported", "Test Game")
        Game.from_data(data).save()

        self.assertTrue((fixtures.games_dir() / "imported_0.json").is_file())
        self.assertEqual(fixtures.read_game("imported_0")["name"], "Test Game")

    def test_write_and_read_fixture(self):
        """The fixture writer produces something `Game.from_data` accepts."""
        from cartridges.games import Game

        fixtures.write_game(
            fixtures.game_data("steam_440", "steam", "Team Fortress 2", hidden=True)
        )
        game = Game.from_data(fixtures.read_game("steam_440"))

        self.assertEqual(game.name, "Team Fortress 2")
        self.assertTrue(game.hidden)


class TestFixtureAssets(fixtures.FixtureTestCase):
    """The generated image assets are the shapes the cover code expects."""

    def test_image(self):
        """A still image is written at the requested size."""
        path = fixtures.image(fixtures.covers_dir() / "imported_0.tiff")

        self.assertTrue(path.is_file())
        self.assertIsNotNone(
            Gio.File.new_for_path(str(path)).query_info(
                "standard::size", Gio.FileQueryInfoFlags.NONE
            )
        )

    def test_animation(self):
        """An animated GIF is written with more than one frame."""
        from PIL import Image

        path = fixtures.animation(fixtures.covers_dir() / "imported_1.gif")

        with Image.open(path) as im:
            self.assertTrue(getattr(im, "is_animated", False))


if __name__ == "__main__":
    unittest.main()
