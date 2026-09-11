# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""`Game`, and the on-disk format it has to keep reading.

The v2.x app wrote files this one still has to load, and it was not strict about
its own spec: flags came out as `0`/`1`, a version declared as a float came out
as a bare `2`, and an executable could be either a string or an argv list.
"""

import contextlib
import unittest

from tests import fixtures


class TestFromData(fixtures.FixtureTestCase):
    """`Game.from_data` accepts what the old app actually wrote."""

    def test_argv_executable_is_quoted_not_joined(self):
        """`play()` runs the result through a shell, so spaces have to survive."""
        from cartridges.games import Game

        game = Game.from_data(
            fixtures.game_data(
                "imported_0",
                "imported",
                "Test Game",
                executable=["/usr/bin/env", "my game"],
            )
        )

        self.assertEqual(game.executable, "/usr/bin/env 'my game'")

    def test_integer_flags(self):
        """JSON `0`/`1` are booleans; `isinstance(1, bool)` is not enough."""
        from cartridges.games import Game

        game = Game.from_data(
            fixtures.game_data(
                "imported_0", "imported", "Test Game", hidden=0, removed=1
            )
        )

        self.assertIs(game.hidden, False)
        self.assertIs(game.removed, True)

    def test_integer_version(self):
        """A spec version of `2` means the same as `2.0`."""
        from cartridges.games import Game

        game = Game.from_data(
            fixtures.game_data("imported_0", "imported", "Test Game", version=2)
        )

        self.assertEqual(game.game_id, "imported_0")

    def test_rejects_a_newer_spec(self):
        """A file from a future version is rejected rather than guessed at."""
        from cartridges.games import Game

        with self.assertRaises(TypeError):
            Game.from_data(
                fixtures.game_data("imported_0", "imported", "Test Game", version=3.0)
            )

    def test_rejects_a_missing_required_key(self):
        """`name` is required."""
        from cartridges.games import Game

        data = fixtures.game_data("imported_0", "imported", "Test Game")
        del data["name"]

        with self.assertRaises(TypeError):
            Game.from_data(data)

    def test_rejects_a_non_string_in_an_argv_executable(self):
        """A list is only an executable if every element is one."""
        from cartridges.games import Game

        with self.assertRaises(TypeError):
            Game.from_data(
                fixtures.game_data(
                    "imported_0", "imported", "Test Game", executable=["env", 1]
                )
            )

    def test_validation_never_raises_anything_but_type_error(self):
        """Callers filter on `TypeError`; anything else is an unhandled crash.

        `isinstance(value, str | list[str])` used to raise `TypeError` too, from
        inside the check rather than from a failed one -- which read as "this
        game is invalid" and dropped every game with an argv executable.
        """
        from cartridges.games import Game

        for value in ([], ["a", "b"], "plain", 1, None, {}, 2.5):
            data = fixtures.game_data("imported_0", "imported", "Test Game")
            data["executable"] = value
            with self.subTest(executable=value), contextlib.suppress(TypeError):
                Game.from_data(data)


class TestPlay(fixtures.FixtureTestCase):
    """`Game.play()` hands back something the UI can check."""

    def test_returns_the_process(self):
        """A working command exits 0."""
        from cartridges.games import Game

        game = Game.from_data(
            fixtures.game_data("imported_0", "imported", "Test Game", executable="true")
        )

        self.assertEqual(game.play().wait(timeout=10), 0)

    def test_a_missing_command_fails_in_the_shell(self):
        """The shell reports it by exiting, which is why `play()` returns it."""
        from cartridges.games import Game

        game = Game.from_data(
            fixtures.game_data(
                "imported_0",
                "imported",
                "Test Game",
                executable="cartridges-no-such-command",
            )
        )

        self.assertNotEqual(game.play().wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
