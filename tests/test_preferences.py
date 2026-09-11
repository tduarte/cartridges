# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Settings that describe sources, and the dialog that presents them.

v2.x had a boolean and a location key per source, hard-coding a registry that
`pkgutil.iter_modules` discovery had already made unnecessary. These are keyed
by source id instead, so dropping a module into `cartridges/sources/` still
needs no edit anywhere else.
"""

import unittest
from collections.abc import Iterator
from pathlib import Path

from cartridges import SETTINGS, sources
from cartridges.games import Game
from cartridges.sources import Source
from tests import fixtures


class _Module:
    """A source module standing in for a launcher, yielding nothing."""

    ID, NAME = "steam", "Fake"
    LOCATIONS: tuple[Path, ...] = ()

    @staticmethod
    def get_games() -> Iterator[Game]:
        """No games; these tests are about whether a scan happens at all."""
        return iter(())


def _source(**attrs: object) -> Source:
    module = type("_Fake", (_Module,), attrs)
    return Source(module, added=1700000000)  # pyright: ignore[reportArgumentType]


class TestDisabling(fixtures.FixtureTestCase):
    """A source the user switched off is present but empty."""

    def test_a_disabled_source_is_not_scanned(self):
        """Not merely filtered afterwards -- the scan never runs.

        Scanning costs disk reads, and a user who turned Steam off should not
        pay for Steam's `libraryfolders.vdf` on every launch.
        """
        SETTINGS.set_strv("disabled-sources", ["steam"])
        scanned = False

        def get_games() -> Iterator[Game]:
            nonlocal scanned
            scanned = True
            return iter(())

        source = _source(get_games=staticmethod(get_games))

        self.assertFalse(scanned)
        self.assertFalse(source.enabled)
        self.assertEqual(source.get_n_items(), 0)

    def test_an_enabled_source_is_scanned(self):
        """The default, with nothing in the setting."""
        scanned = False

        def get_games() -> Iterator[Game]:
            nonlocal scanned
            scanned = True
            return iter(())

        source = _source(get_games=staticmethod(get_games))

        self.assertTrue(scanned)
        self.assertTrue(source.enabled)

    def test_switching_one_off_writes_the_setting(self):
        """The row in preferences drives the property, not the key directly."""
        source = _source()

        source.enabled = False

        self.assertEqual(SETTINGS.get_strv("disabled-sources"), ["steam"])

    def test_switching_one_back_on_removes_it(self):
        """Off and on again must not leave the id behind."""
        SETTINGS.set_strv("disabled-sources", ["heroic", "steam"])
        source = _source()

        source.enabled = True

        self.assertEqual(SETTINGS.get_strv("disabled-sources"), ["heroic"])

    def test_the_setting_changing_elsewhere_notifies(self):
        """`gsettings set`, or another window -- the switch has to follow."""
        source = _source()
        seen: list[bool] = []
        source.connect("notify::enabled", lambda *_: seen.append(source.enabled))

        SETTINGS.set_strv("disabled-sources", ["steam"])

        self.assertEqual(seen, [False])


class TestLocations(fixtures.FixtureTestCase):
    """Where a source reads from, and where the user said it should."""

    def test_the_first_candidate_that_exists_wins(self):
        """The behaviour every `_data_dir()` had before the setting existed."""
        missing, present = self._dirs("missing", "present")
        missing.rmdir()

        self.assertEqual(sources.resolve("steam", (missing, present)), present)

    def test_nothing_found_is_a_file_not_found_error(self):
        """Which `Source.__init__` reads as a launcher that is not installed."""
        missing, _ = self._dirs("missing", "present")
        missing.rmdir()

        with self.assertRaises(FileNotFoundError):
            sources.resolve("steam", (missing,))

    def test_an_override_beats_every_candidate(self):
        """Including one that exists: the user said where this lives."""
        elsewhere, present = self._dirs("elsewhere", "present")
        sources.set_location("steam", elsewhere)

        self.assertEqual(sources.resolve("steam", (present,)), elsewhere)

    def test_a_stale_override_does_not_fall_back(self):
        """Silently reading somewhere else is worse than reading nothing.

        An unmounted drive should leave the source empty, not quietly go back
        to the copy in the home directory it was pointed away from.
        """
        elsewhere, present = self._dirs("elsewhere", "present")
        sources.set_location("steam", elsewhere)
        elsewhere.rmdir()

        with self.assertRaises(FileNotFoundError):
            sources.resolve("steam", (present,))

    def test_clearing_an_override_restores_the_candidates(self):
        """The reset button next to the location row."""
        elsewhere, present = self._dirs("elsewhere", "present")
        sources.set_location("steam", elsewhere)
        sources.set_location("steam", None)

        self.assertIsNone(sources.location("steam"))
        self.assertEqual(sources.resolve("steam", (present,)), present)

    def test_one_override_does_not_disturb_another(self):
        """They share a single dictionary-valued key."""
        first, second = self._dirs("first", "second")
        sources.set_location("steam", first)
        sources.set_location("lutris", second)

        self.assertEqual(sources.location("steam"), first)
        self.assertEqual(sources.location("lutris"), second)

    def test_a_source_reports_the_locations_its_module_declares(self):
        """Declaring `LOCATIONS` is the whole of what earns a location row."""
        first, second = self._dirs("first", "second")

        self.assertEqual(_source(LOCATIONS=(first, second)).locations, (first, second))
        self.assertEqual(_source().locations, ())

    def _dirs(self, *names: str) -> tuple[Path, ...]:
        paths = tuple(fixtures.data_dir() / "launchers" / name for name in names)
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)

        return paths


class TestSteamLocation(fixtures.FixtureTestCase):
    """The override reaches a real source module, not just `resolve`."""

    def test_steam_reads_from_where_it_was_pointed(self):
        """`source-locations` is what makes a second library work at all."""
        from cartridges.sources import steam

        elsewhere = fixtures.data_dir() / "elsewhere" / "Steam"
        (elsewhere / "steamapps").mkdir(parents=True)
        sources.set_location("steam", elsewhere)

        self.assertEqual(steam._data_dir(), elsewhere)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]


if __name__ == "__main__":
    unittest.main()
