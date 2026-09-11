# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""RetroArch and Bottles, the two sources v2.x had that the rewrite regained.

Both read configuration written by another program, so the fixtures here copy
the real formats exactly: RetroArch's `key = "value"` config and its JSON
playlists, and the block YAML `yaml.dump` produces for Bottles.
"""

import json
from hashlib import md5
from pathlib import Path

from tests import fixtures


def _retroarch_root() -> Path:
    from cartridges.sources import CONFIG

    return CONFIG / "retroarch"


def _write_config(root: Path, playlists: str, thumbnails: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    config = root / "retroarch.cfg"
    config.write_text(
        "\n".join((
            'video_driver = "gl"',
            f'playlist_directory = "{playlists}"',
            f'thumbnails_directory = "{thumbnails}"',
        )),
        encoding="utf-8",
    )
    return config


def _write_playlist(root: Path, name: str, items: list[dict[str, str]], **extra: str):
    playlists = root / "playlists"
    playlists.mkdir(parents=True, exist_ok=True)
    (playlists / f"{name}.lpl").write_text(
        json.dumps({"default_core_path": "", "items": items} | extra),
        encoding="utf-8",
    )


def _item(
    path: str, label: str, core: str = "/cores/test_libretro.so"
) -> dict[str, str]:
    return {"path": path, "label": label, "core_path": core}


class TestRetroArch(fixtures.FixtureTestCase):
    """The RetroArch source reads playlists through `retroarch.cfg`."""

    def setUp(self):
        """Point every test at a fresh config that already knows its paths."""
        super().setUp()
        self.root = _retroarch_root()
        _write_config(
            self.root, str(self.root / "playlists"), str(self.root / "thumbnails")
        )

    def test_a_playlist_item_becomes_a_game(self):
        """The id is the md5 of the ROM path, which is what v2.x stored."""
        from cartridges.sources import retroarch

        _write_playlist(self.root, "Nintendo", [_item("/roms/game.nes", "Game")])
        games = list(retroarch.get_games())

        self.assertEqual(len(games), 1)
        self.assertEqual(
            games[0].game_id,
            f"retroarch_{md5(b'/roms/game.nes').hexdigest()}",  # noqa: S324
        )
        self.assertEqual(games[0].name, "Game")
        self.assertEqual(games[0].source, "retroarch")

    def test_an_item_without_a_core_falls_back_to_the_playlist_default(self):
        """`DETECT` means the item defers, so the playlist's core is used."""
        from cartridges.sources import retroarch

        _write_playlist(
            self.root,
            "Nintendo",
            [_item("/roms/a.nes", "A", core="DETECT")],
            default_core_path="/cores/fallback_libretro.so",
        )

        self.assertIn("fallback_libretro.so", next(retroarch.get_games()).executable)

    def test_an_item_with_no_core_anywhere_is_skipped_once(self):
        """One error names the playlist, not one error for every game in it."""
        from cartridges import errors
        from cartridges.sources import retroarch

        _write_playlist(
            self.root,
            "Nintendo",
            [
                _item("/roms/a.nes", "A", core="DETECT"),
                _item("/roms/b.nes", "B", core="DETECT"),
                _item("/roms/c.nes", "C"),
            ],
        )
        games = list(retroarch.get_games())
        queued = errors.drain()

        self.assertEqual([game.name for game in games], ["C"])
        self.assertEqual(len(queued), 1)
        self.assertIn("Nintendo", queued[0].subtitle)

    def test_a_rom_path_with_spaces_survives_the_shell(self):
        """`play()` runs the command through a shell, so it has to be quoted."""
        from cartridges.sources import retroarch

        _write_playlist(self.root, "Nintendo", [_item("/roms/my game.nes", "Game")])

        self.assertIn("'/roms/my game.nes'", next(retroarch.get_games()).executable)

    def test_boxart_is_found_through_the_sanitised_label(self):
        """RetroArch replaces the characters a filename cannot hold."""
        from cartridges.sources import retroarch

        _write_playlist(self.root, "Nintendo", [_item("/roms/a.nes", "A: B/C")])
        fixtures.image(
            self.root / "thumbnails" / "Nintendo" / "Named_Boxarts" / "A_ B_C.png"
        )

        self.assertIsNotNone(next(retroarch.get_games()).cover)

    def test_a_relative_directory_resolves_against_the_config_root(self):
        """A value starting with `:` is RetroArch's own relative-path form."""
        from cartridges.sources import retroarch

        _write_config(self.root, ":/playlists", ":/thumbnails")
        _write_playlist(self.root, "Nintendo", [_item("/roms/a.nes", "A")])

        self.assertEqual(len(list(retroarch.get_games())), 1)

    def test_a_malformed_playlist_costs_only_itself(self):
        """One bad file must not swallow the playlists after it."""
        from cartridges.sources import retroarch

        _write_playlist(self.root, "Good", [_item("/roms/a.nes", "A")])
        (self.root / "playlists" / "Broken.lpl").write_text("{", encoding="utf-8")

        self.assertEqual(len(list(retroarch.get_games())), 1)

    def test_a_missing_config_yields_nothing(self):
        """A launcher that is not installed is the normal empty case."""
        from cartridges.sources import Source, retroarch

        (self.root / "retroarch.cfg").unlink()

        with fixtures.application():
            self.assertEqual(Source(retroarch, 0).get_n_items(), 0)


def _bottles_root() -> Path:
    from cartridges.sources import DATA

    return DATA / "bottles"


def _write_library(root: Path, body: str):
    root.mkdir(parents=True, exist_ok=True)
    (root / "library.yml").write_text(body, encoding="utf-8")


_ENTRY = """\
2f1b0d4a-0000-0000-0000-000000000001:
    id: 2f1b0d4a-0000-0000-0000-000000000001
    name: Example Game
    bottle:
        name: My Bottle
        path: My Bottle
    thumbnail: grid:cover.png
"""


class TestBottles(fixtures.FixtureTestCase):
    """The Bottles source reads `library.yml` without a YAML dependency."""

    def setUp(self):
        """Locate the Bottles data directory inside the fixture tree."""
        super().setUp()
        self.root = _bottles_root()

    def test_a_library_entry_becomes_a_game(self):
        """The executable is the URL form, which works across sandboxes."""
        from cartridges.sources import bottles

        _write_library(self.root, _ENTRY)
        games = list(bottles.get_games())

        self.assertEqual(len(games), 1)
        self.assertEqual(games[0].name, "Example Game")
        self.assertEqual(
            games[0].game_id, "bottles_2f1b0d4a-0000-0000-0000-000000000001"
        )
        self.assertIn('bottles:run/"My Bottle"/"Example Game"', games[0].executable)

    def test_an_empty_library_is_not_an_error(self):
        """Bottles writes `{}` when nothing has been added."""
        from cartridges.sources import bottles

        _write_library(self.root, "{}\n")

        self.assertEqual(list(bottles.get_games()), [])

    def test_the_cover_comes_from_the_bottle_grids_directory(self):
        """`thumbnail` is `grid:<file>`; only the part after the colon is one."""
        from cartridges.sources import bottles

        _write_library(self.root, _ENTRY)
        fixtures.image(self.root / "bottles" / "My Bottle" / "grids" / "cover.png")

        self.assertIsNotNone(next(bottles.get_games()).cover)

    def test_a_custom_bottles_path_is_honoured(self):
        """`data.yml` may move the bottles themselves somewhere else."""
        from cartridges.sources import bottles

        elsewhere = fixtures.data_dir() / "elsewhere"
        _write_library(self.root, _ENTRY)
        (self.root / "data.yml").write_text(
            f"custom_bottles_path: {elsewhere}\nfunding_prompt_count: 3\n",
            encoding="utf-8",
        )
        fixtures.image(elsewhere / "My Bottle" / "grids" / "cover.png")

        self.assertIsNotNone(next(bottles.get_games()).cover)

    def test_an_entry_missing_its_bottle_is_skipped(self):
        """A half-written record must not end the scan."""
        from cartridges.sources import bottles

        _write_library(
            self.root,
            "broken:\n    name: No Bottle\n" + _ENTRY,
        )
        games = list(bottles.get_games())

        self.assertEqual([game.name for game in games], ["Example Game"])
