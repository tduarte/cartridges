# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Covers the user chose, written and read back.

`COVERS_DIR` was read by exactly one call site and written by nothing, so a
custom cover was structurally unreachable. These are the write half and the
lookup that makes it apply to every source.
"""

import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from PIL import Image

from cartridges import cover, sources
from cartridges.games import Game
from cartridges.sources import imported
from cartridges.ui import games as ui_games
from tests import fixtures


class _Module:
    """A source module standing in for a launcher, yielding what it was given."""

    ID, NAME = "steam", "Fake"

    def __init__(self, *games: Game):
        self._games = games

    def get_games(self) -> Generator[Game]:
        """Installed games."""
        yield from self._games


def _scratch() -> Path:
    return fixtures.data_dir() / "scratch"


class TestSave(fixtures.FixtureTestCase):
    """One game has one cover, in one of two formats."""

    def test_a_still_image_is_stored_as_tiff(self):
        """`.tiff` is what v2.x wrote and what the search provider will read."""
        cover.save("steam_440", Image.open(fixtures.image(_scratch() / "in.png")))

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertFalse((fixtures.covers_dir() / "steam_440.gif").exists())

    def test_an_animation_is_stored_as_gif(self):
        """Animation is preserved rather than flattened to a first frame."""
        cover.save("steam_440", Image.open(fixtures.animation(_scratch() / "in.gif")))

        path = fixtures.covers_dir() / "steam_440.gif"
        self.assertTrue(path.is_file())
        with Image.open(path) as stored:
            # Both live on the plugin class rather than on `Image`, which is why
            # `cover.save` reaches for them the same way.
            self.assertTrue(getattr(stored, "is_animated", False))
            self.assertEqual(getattr(stored, "n_frames", 1), 3)

    def test_saving_an_animation_removes_the_still(self):
        """Otherwise the stale variant answers first on the next lookup."""
        cover.save("steam_440", Image.open(fixtures.image(_scratch() / "in.png")))
        cover.save("steam_440", Image.open(fixtures.animation(_scratch() / "in.gif")))

        self.assertTrue((fixtures.covers_dir() / "steam_440.gif").is_file())
        self.assertFalse((fixtures.covers_dir() / "steam_440.tiff").exists())

    def test_saving_a_still_removes_the_animation(self):
        """The inverse, which is the direction that actually bit v2.x."""
        cover.save("steam_440", Image.open(fixtures.animation(_scratch() / "in.gif")))
        cover.save("steam_440", Image.open(fixtures.image(_scratch() / "in.png")))

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertFalse((fixtures.covers_dir() / "steam_440.gif").exists())

    def test_an_oversized_image_is_bounded_but_keeps_its_shape(self):
        """A photo dropped in at full resolution is not worth a 100MB texture."""
        source = fixtures.image(_scratch() / "big.png", size=(4000, 2000))

        cover.save("steam_440", Image.open(source))

        with Image.open(fixtures.covers_dir() / "steam_440.tiff") as stored:
            self.assertLessEqual(stored.width, cover.MAX_SIZE[0])
            self.assertLessEqual(stored.height, cover.MAX_SIZE[1])
            self.assertAlmostEqual(stored.width / stored.height, 2.0, places=2)

    def test_an_id_with_a_separator_cannot_escape_the_covers_directory(self):
        """Covers derive their names the same way games do."""
        cover.save("steam_../escaped", Image.open(fixtures.image(_scratch() / "i.png")))

        self.assertFalse((fixtures.data_dir() / "escaped.tiff").exists())
        self.assertTrue(any(fixtures.covers_dir().glob("*.tiff")))


class TestConvert(fixtures.FixtureTestCase):
    """Whatever the user picked, it becomes something storable."""

    def test_a_png_round_trips(self):
        """Save, look it up again, and get a paintable of the right shape."""
        image = fixtures.not_none(cover.convert(fixtures.image(_scratch() / "in.png")))

        cover.save("steam_440", image)
        paintable = fixtures.not_none(cover.for_game("steam_440"))

        self.assertEqual(paintable.get_intrinsic_width(), 200)
        self.assertEqual(paintable.get_intrinsic_height(), 300)

    def test_an_svg_goes_through_the_texture_fallback(self):
        """PIL cannot open one; GDK can, and most icon art is SVG."""
        image = fixtures.not_none(cover.convert(fixtures.svg(_scratch() / "in.svg")))

        cover.save("steam_440", image)

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertIsNotNone(cover.for_game("steam_440"))

    def test_something_that_is_not_an_image_is_not_a_crash(self):
        """The file came from a chooser or a drop, so this is a thing users do."""
        path = _scratch() / "notes.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not an image", encoding="utf-8")

        self.assertIsNone(cover.convert(path))


class TestOverride(fixtures.FixtureTestCase):
    """The user's cover wins, for every source."""

    def test_a_stored_cover_replaces_what_the_scan_found(self):
        """Before this, only manually added games could have a custom cover."""
        cover.save("steam_440", Image.open(fixtures.image(_scratch() / "mine.png")))
        scanned = cover.at_path(fixtures.image(_scratch() / "capsule.png", (92, 43)))

        module = _Module(
            Game(
                executable="true",
                game_id="steam_440",
                source="steam",
                name="TF2",
                cover=scanned,
            )
        )
        (game,) = list(sources.Source(module, int(time.time())))

        self.assertIsNot(game.cover, scanned)
        self.assertIsNotNone(game.cover)
        self.assertEqual(game.cover.get_intrinsic_width(), 200)

    def test_a_game_without_a_stored_cover_keeps_the_one_it_came_with(self):
        """The override is an override, not a replacement."""
        scanned = cover.at_path(fixtures.image(_scratch() / "capsule.png", (92, 43)))

        module = _Module(
            Game(
                executable="true",
                game_id="steam_440",
                source="steam",
                name="TF2",
                cover=scanned,
            )
        )
        (game,) = list(sources.Source(module, int(time.time())))

        self.assertIs(game.cover, scanned)


class TestRemove(fixtures.FixtureTestCase):
    """Removing leaves neither variant behind."""

    def test_both_variants_go(self):
        """Either one left would keep answering for a game with no cover."""
        covers = fixtures.covers_dir()
        fixtures.image(covers / "steam_440.tiff")
        fixtures.animation(covers / "steam_440.gif")

        cover.remove("steam_440")

        self.assertEqual(list(covers.glob("steam_440.*")), [])
        self.assertIsNone(cover.for_game("steam_440"))

    def test_removing_nothing_is_not_an_error(self):
        """A game with no cover is the normal case."""
        cover.remove("steam_440")


class TestEditing(fixtures.FixtureTestCase):
    """The edit page stages a cover; Apply is what stores it."""

    def test_a_cover_staged_for_a_new_game_survives_the_game_being_created(self):
        """A manually added game has no other way to get artwork at all."""
        with fixtures.application():
            sources.load()

            editable = ui_games.GameEditable(executable="true", name="Three")
            editable.stage_cover(Image.open(fixtures.image(_scratch() / "in.png")))
            editable.apply()
            game = cast(Game, editable.game)

        self.assertTrue((fixtures.covers_dir() / f"{game.game_id}.tiff").is_file())
        self.assertIsNotNone(game.cover)

    def test_an_edit_that_never_mentions_the_cover_leaves_it_alone(self):
        """Renaming a game must not throw away the artwork it already had."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        cover.save("imported_0", Image.open(fixtures.image(_scratch() / "in.png")))

        with self._editable("Two") as editable:
            editable.apply()

        self.assertTrue((fixtures.covers_dir() / "imported_0.tiff").is_file())

    def test_staging_a_removal_deletes_the_stored_cover(self):
        """The only way back out of a cover the user no longer wants."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        cover.save("imported_0", Image.open(fixtures.image(_scratch() / "in.png")))

        with self._editable("One") as editable:
            editable.stage_cover_removal()
            editable.apply()

            self.assertIsNone(cast(Game, editable.game).cover)

        self.assertEqual(list(fixtures.covers_dir().glob("imported_0.*")), [])

    def test_a_staged_cover_replaces_the_one_on_disk(self):
        """Both variants cannot stand: the stale one would answer first."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        cover.save("imported_0", Image.open(fixtures.image(_scratch() / "in.png")))

        with self._editable("One") as editable:
            editable.stage_cover(Image.open(fixtures.animation(_scratch() / "a.gif")))
            editable.apply()

        self.assertTrue((fixtures.covers_dir() / "imported_0.gif").is_file())
        self.assertFalse((fixtures.covers_dir() / "imported_0.tiff").exists())

    def test_nothing_is_removable_until_the_user_has_a_cover_of_their_own(self):
        """A launcher's own artwork is not the user's to delete."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))

        with self._editable("One") as editable:
            self.assertFalse(editable.removable)

            editable.stage_cover(Image.open(fixtures.image(_scratch() / "in.png")))
            self.assertTrue(editable.removable)

            editable.stage_cover_removal()
            self.assertFalse(editable.removable)

    def test_a_stored_cover_is_removable_from_the_moment_the_page_opens(self):
        """Otherwise the button that undoes a custom cover never appears."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        cover.save("imported_0", Image.open(fixtures.image(_scratch() / "in.png")))

        with self._editable("One") as editable:
            self.assertTrue(editable.removable)

    def test_moving_to_another_game_discards_what_was_staged(self):
        """One editable serves every game the details page shows."""
        fixtures.write_game(fixtures.game_data("imported_0", "imported", "One"))
        fixtures.write_game(fixtures.game_data("imported_1", "imported", "Two"))

        with self._editable("One") as editable:
            editable.stage_cover(Image.open(fixtures.image(_scratch() / "in.png")))
            editable.game = next(
                game
                for game in sources.get(imported.ID)
                if game.game_id != "imported_0"
            )
            editable.apply()

        self.assertEqual(list(fixtures.covers_dir().glob("*")), [])

    @contextmanager
    def _editable(self, name: str) -> Generator[ui_games.GameEditable]:
        with fixtures.application():
            sources.load()
            game = next(
                game
                for game in sources.get(imported.ID)
                if game.game_id == "imported_0"
            )
            yield ui_games.GameEditable(game=game, executable="true", name=name)


class TestFromIcon(fixtures.FixtureTestCase):
    """A launcher's icon becomes a cover by sitting on a wash of its colours."""

    def test_an_icon_fills_the_whole_cover(self):
        """The wash reaches the edges, so the grid never shows a bare plate."""
        path = fixtures.image(_scratch() / "icon.png", (64, 64), "red")

        paintable = fixtures.not_none(cover.from_icon(path))

        self.assertEqual(
            (paintable.get_intrinsic_width(), paintable.get_intrinsic_height()),
            (cover.WIDTH, cover.HEIGHT),
        )

    def test_the_wash_takes_its_colour_from_the_icon(self):
        """A red icon washes red, not grey: the whole point of the 2x2 step."""
        red, green, blue, alpha = self._corner(
            fixtures.image(_scratch() / "icon.png", (64, 64), "red")
        )

        self.assertGreater(red, 200)
        self.assertLess(max(green, blue), 60)
        self.assertEqual(alpha, 255)

    def test_a_half_transparent_margin_counts_for_half(self):
        """Colour is weighted by coverage when the icon is scaled down.

        Without that a faint wash reads as strongly as an opaque one, which is
        a ghost of a background rather than a background.
        """
        path = _scratch() / "icon.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        icon = Image.new("RGBA", (64, 64), (0, 255, 0, 128))
        icon.paste((255, 0, 0, 255), (24, 24, 40, 40))
        icon.save(path)

        _, green, _, _ = self._corner(path)

        # 255 at full weight, ~128 at half. Anything above that is unweighted.
        self.assertLess(green, 160)

    def test_an_icon_that_is_not_there_is_quiet(self):
        """A source asks for an icon speculatively, and often there is none.

        A traceback per missing icon on every startup is noise, not a log.
        """
        with self.assertNoLogs("cartridges.cover", level="ERROR"):
            self.assertIsNone(cover.from_icon(_scratch() / "missing.png"))

    def test_something_that_is_not_an_icon_is_not_a_crash(self):
        """A source hands over whatever the icon theme resolved to."""
        path = _scratch() / "icon.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not an image", encoding="utf-8")

        self.assertIsNone(cover.from_icon(path))

    def _corner(self, path: Path) -> tuple[int, int, int, int]:
        """Read the wash at the top left, where the icon itself never reaches."""
        wash = fixtures.not_none(cover.composite_icon(path))
        return cast("tuple[int, int, int, int]", wash.getpixel((2, 2)))


class TestDownloads(fixtures.FixtureTestCase):
    """The count a progress bar is drawn from."""

    def test_nothing_in_flight_shows_nothing(self):
        """The bar is hidden at rest, which is most of the time."""
        self.assertFalse(cover.downloads.active)
        self.assertEqual(cover.downloads.fraction, 0.0)

    def test_the_first_download_is_active_at_zero(self):
        """Not `fraction > 0`: one download in flight is a full bar's worth.

        A bar shown only once something had finished would stay hidden for the
        whole of a single-cover fetch, which is the case it is most needed in.
        """
        cover.downloads.started()

        self.assertTrue(cover.downloads.active)
        self.assertEqual(cover.downloads.fraction, 0.0)

    def test_the_bar_fills_as_they_land(self):
        """Two out, one back, and the bar is where it should be."""
        cover.downloads.started()
        cover.downloads.started()
        cover.downloads.finished()

        self.assertEqual(cover.downloads.fraction, 0.5)
        self.assertTrue(cover.downloads.active)

    def test_the_last_one_back_puts_the_bar_away(self):
        """And resets, or the next scan would start part-full."""
        for _ in range(3):
            cover.downloads.started()
        for _ in range(3):
            cover.downloads.finished()

        self.assertFalse(cover.downloads.active)
        self.assertEqual(cover.downloads.fraction, 0.0)

        cover.downloads.started()
        self.assertEqual(cover.downloads.fraction, 0.0)

    def test_a_scan_starting_while_another_runs_does_not_overfill(self):
        """`refresh()` can add to a batch that is already going."""
        cover.downloads.started()
        cover.downloads.finished()
        cover.downloads.started()
        cover.downloads.started()
        cover.downloads.finished()

        self.assertLessEqual(cover.downloads.fraction, 1.0)
        self.assertTrue(cover.downloads.active)
