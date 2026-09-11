# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Source plugins, exercised against synthetic launcher data.

Each source module is a generator over files on disk, so a fixture tree is
enough to drive one end to end without any launcher installed.
"""

import unittest
from pathlib import Path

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

        self.assertIsNotNone(next(waydroid.get_games()).cover)

    def test_a_missing_icon_is_not_fatal(self):
        """Most entries have no icon; that is not an error."""
        from cartridges.sources import waydroid

        _waydroid_entry("com.example.game")

        self.assertIsNone(next(waydroid.get_games()).cover)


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


if __name__ == "__main__":
    unittest.main()
