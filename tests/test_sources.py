# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Source plugins, exercised against synthetic launcher data.

Each source module is a generator over files on disk, so a fixture tree is
enough to drive one end to end without any launcher installed.
"""

import unittest
from pathlib import Path
from unittest import mock

from tests import fixtures


def _applications_dir() -> Path:
    from cartridges.sources import DATA

    return DATA / "applications"


def _waydroid_entry(apk_id: str, name: str = "Example Game", **keys: str) -> Path:
    return fixtures.desktop_entry(
        _applications_dir() / f"waydroid.{apk_id}.desktop",
        Name=name,
        Exec=f"waydroid app launch {apk_id}",
        Type="Application",
        **keys,
    )


class TestWaydroid(fixtures.FixtureTestCase):
    """The Waydroid source reads the launchers Waydroid generates."""

    def test_game_id_is_prefixed(self):
        """An entry yields one game whose id carries the `waydroid_` prefix."""
        from cartridges.sources import waydroid

        _waydroid_entry("com.example.game")
        games = list(waydroid.get_games())

        self.assertEqual(len(games), 1)
        self.assertEqual(games[0].game_id, "waydroid_com.example.game")
        self.assertEqual(games[0].source, "waydroid")
        self.assertEqual(games[0].name, "Example Game")
        self.assertEqual(games[0].executable, "waydroid app launch com.example.game")

    def test_system_apps_are_skipped(self):
        """Waydroid's own bundled applications are not games."""
        from cartridges.sources import waydroid

        _waydroid_entry("com.android.settings", name="Settings")

        self.assertEqual(list(waydroid.get_games()), [])

    def test_a_malformed_entry_does_not_end_the_scan(self):
        """One unreadable file must not swallow every game after it."""
        from cartridges.sources import waydroid

        _applications_dir().mkdir(parents=True, exist_ok=True)
        (_applications_dir() / "waydroid.broken.desktop").write_text(
            "not a desktop entry", encoding="utf-8"
        )
        _waydroid_entry("com.example.game")

        self.assertEqual(len(list(waydroid.get_games())), 1)

    def test_cover_is_read_from_the_icon_directory(self):
        """An icon next to the Waydroid data is padded into a cover."""
        from cartridges.sources import DATA, waydroid

        _waydroid_entry("com.example.game")
        fixtures.image(
            DATA / "waydroid" / "data" / "icons" / "com.example.game.png",
            size=(128, 128),
        )

        game = next(waydroid.get_games())

        self.assertIsNotNone(game.cover)

        # And it says what it is. An Android launcher icon on a colour wash is
        # a stand-in this app drew, which is what lets `sgdb.wanted()` look the
        # game up without reaching over artwork anybody made.
        self.assertTrue(game.cover_is_icon)

    def test_a_missing_icon_is_not_fatal(self):
        """Most entries have no icon; that is not an error."""
        from cartridges.sources import waydroid

        _waydroid_entry("com.example.game")
        game = next(waydroid.get_games())

        self.assertIsNone(game.cover)

        # Nothing to stand in for, so nothing to claim is standing in.
        self.assertFalse(game.cover_is_icon)


class TestDesktop(fixtures.FixtureTestCase):
    """The desktop source defers to the launcher-specific sources."""

    def test_waydroid_entries_are_not_imported_twice(self):
        """Waydroid writes into the same directory the desktop source scans.

        Its entries are categorised `Game`, so without the executable blacklist
        every Waydroid game would appear twice in the library.
        """
        from cartridges.sources import desktop

        _waydroid_entry("com.example.game", Categories="Game;")

        ids = {game.game_id for game in desktop.get_games()}
        self.assertNotIn("desktop_waydroid.com.example.game", ids)

    def test_steam_shortcuts_are_not_imported_twice(self):
        """Steam writes a launcher shortcut for every game it installs.

        The blacklisted URL is the shortcut's *argument*, not its command, so
        matching it only at the start of `Exec` let every Steam game through
        here as well as through the Steam source -- with its 32px launcher icon
        standing in for the capsule art the real entry has.
        """
        from cartridges.sources import desktop

        fixtures.desktop_entry(
            _applications_dir() / "A Way Out.desktop",
            Name="A Way Out",
            Exec="steam steam://rungameid/1222700",
            Type="Application",
            Categories="Game;",
        )

        ids = {game.game_id for game in desktop.get_games()}
        self.assertNotIn("desktop_A Way Out", ids)


class TestSourceHost(fixtures.FixtureTestCase):
    """A broken source must not take the app down with it."""

    def test_a_corrupt_database_yields_an_empty_source(self):
        """`sqlite3.Error` is not an `OSError`, and this runs in `do_startup`."""
        from cartridges.sources import CONFIG, Source, itch

        db = CONFIG / "itch" / "db" / "butler.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"not a database")

        with (
            fixtures.application(),
            self.assertLogs("cartridges.sources", level="ERROR") as logs,
        ):
            source = Source(itch, 0)

        self.assertEqual(source.get_n_items(), 0)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("itch", logs.output[0])

    def test_a_missing_launcher_is_not_an_error(self):
        """Most users are missing most launchers; that is not worth an error."""
        from cartridges.sources import Source, itch

        with (
            fixtures.application(),
            self.assertNoLogs("cartridges.sources", level="INFO"),
        ):
            source = Source(itch, 0)

        self.assertEqual(source.get_n_items(), 0)

    def test_a_friendly_error_is_queued_for_the_user(self):
        """Nothing can show a dialog yet; `do_activate` drains the queue."""
        from cartridges import errors
        from cartridges.errors import FriendlyError
        from cartridges.sources import Source

        class _Broken:
            ID, NAME = "broken", "Broken"

            @staticmethod
            def get_games():
                title, subtitle = "Broken", "Nothing to see here"
                raise FriendlyError(title, subtitle)
                yield  # pragma: no cover

        self.addCleanup(errors.drain)
        source = Source(_Broken, 0)  # pyright: ignore[reportArgumentType]

        self.assertEqual(source.get_n_items(), 0)
        queued = errors.drain()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].title, "Broken")


class TestDesktopPaths(fixtures.FixtureTestCase):
    """The desktop source resolves its paths lazily."""

    def test_no_desktop_directory(self):
        """`get_user_special_dir` returns None when there is no desktop dir.

        It used to be resolved at module import time, where `Path(None)` raised
        before any source guard could see it -- and a source module that fails
        to import takes down `do_startup`.
        """
        from gi.repository import GLib

        from cartridges.sources import desktop

        fixtures.desktop_entry(
            _applications_dir() / "fixture-game.desktop",
            Name="Fixture Game",
            Exec="true",
            Type="Application",
            Categories="Game;",
        )

        with mock.patch.object(GLib, "get_user_special_dir", return_value=None):
            ids = {game.game_id for game in desktop.get_games()}

        self.assertIn("desktop_fixture-game", ids)


if __name__ == "__main__":
    unittest.main()
