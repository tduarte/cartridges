# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Cover art from SteamGridDB.

The API belongs to somebody else, so the suite runs its own: a local HTTP
server answering the same two endpoints, over a real socket, through the real
`urllib`. Only the host differs -- every status code, header, JSON shape and
image byte below is one the module genuinely parses, and a mock of `urlopen`
would have proved nothing but that the mock was called. What is left for a
human is whether steamgriddb.com still behaves like this.
"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from typing import Any, Self
from unittest.mock import patch

from PIL import Image

from cartridges import SETTINGS, cover, errors, sgdb
from cartridges.games import Game
from tests import fixtures

# Long enough to be recognisably not a real one, and it never leaves this file.
_KEY = "a-key-the-api-takes"
_SGDB_ID = 4242
_SIZE = (600, 900)


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", _SIZE, "teal").save(buffer, format="PNG")
    return buffer.getvalue()


def _gif() -> bytes:
    buffer = BytesIO()
    frames = [Image.new("RGB", _SIZE, (index * 60, 0, 120)) for index in range(3)]
    frames[0].save(
        buffer,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return buffer.getvalue()


class _Api:
    """A local stand-in for the SteamGridDB API.

    Serves on a thread for the length of one test, records what it was asked
    for, and answers out of whatever the test set up.
    """

    def __init__(
        self,
        *,
        key: str = _KEY,
        known: bool = True,
        still: bool = True,
        animated: bool = False,
    ):
        self.key = key
        self.known = known
        self.still = still
        self.animated = animated
        self.requests: list[str] = []
        self.agents: list[str | None] = []

    def __enter__(self) -> Self:
        """Start serving on a port the kernel picks."""
        api = self

        class Handler(BaseHTTPRequestHandler):
            """One request, answered by the `_Api` that started this server."""

            def do_GET(self):
                """Answer a GET."""
                api.respond(self)

            # Signature copied from `BaseHTTPRequestHandler`, `format` and all:
            # an override that tightens a parameter to position-only is one
            # Pyright refuses in strict mode, and it is the base class that
            # named it after a builtin.
            def log_message(self, format: str, *args: object):  # noqa: A002
                """Say nothing: a passing test should print nothing."""

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.url = f"{self.origin}/api/v2/"

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        return self

    def __exit__(self, *_args: object):
        """Stop serving."""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def respond(self, handler: BaseHTTPRequestHandler):
        """Answer one request the way the real API would."""
        self.requests.append(handler.path)
        self.agents.append(handler.headers.get("User-Agent"))
        route = handler.path.removeprefix("/api/v2/")

        if route != handler.path:
            if handler.headers.get("Authorization") != f"Bearer {self.key}":
                self.reply(handler, 401, {"success": False, "errors": ["Unauthorized"]})
                return

            self.api(handler, route)
            return

        if handler.path in ("/grid.png", "/grid.gif"):
            body = _gif() if handler.path.endswith(".gif") else _png()
            handler.send_response(200)
            handler.send_header("Content-Type", "image/*")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
            return

        self.reply(handler, 404, {"success": False, "errors": ["Not found"]})

    def api(self, handler: BaseHTTPRequestHandler, route: str):
        """Answer one of the two endpoints the module knows about."""
        if route.startswith("search/autocomplete/"):
            found = [{"id": _SGDB_ID, "name": "Fixture"}] if self.known else []
            self.reply(handler, 200, {"success": True, "data": found})
            return

        if route.startswith(f"grids/game/{_SGDB_ID}"):
            wants_animated = "types=animated" in route
            have = self.animated if wants_animated else self.still
            suffix = "gif" if wants_animated else "png"
            grids = [{"url": f"{self.origin}/grid.{suffix}"}] if have else []
            self.reply(handler, 200, {"success": True, "data": grids})
            return

        self.reply(handler, 404, {"success": False, "errors": ["Not found"]})

    def reply(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        payload: dict[str, object],
    ):
        """Send `payload` as JSON with `status`."""
        body = json.dumps(payload).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def searches(self) -> list[str]:
        """Every lookup by name this was asked for."""
        return [path for path in self.requests if "search/autocomplete/" in path]

    def grids(self) -> list[str]:
        """Every request for a grid image's address."""
        return [path for path in self.requests if "grids/game/" in path]


class _SgdbTestCase(fixtures.FixtureTestCase):
    """A case with the module pointed at a local API for its own length."""

    def api(self, **kwargs: Any) -> _Api:
        """Start the stand-in API and aim the module at it."""
        api = self.enterContext(_Api(**kwargs))
        self.enterContext(patch.object(sgdb, "BASE_URL", api.url))
        return api

    def game(self, **kwargs: Any) -> Game:
        """Build a game with nothing set on it but what is asked for."""
        return Game(game_id="steam_440", source="steam", name="Fixture Game", **kwargs)

    def configure(self, **settings: Any):
        """Switch the feature on with a key, plus whatever else is asked for."""
        SETTINGS.set_string("sgdb-key", _KEY)
        SETTINGS.set_boolean("sgdb", value=True)

        for key, value in settings.items():
            SETTINGS.set_boolean(key, value)


class TestGuards(_SgdbTestCase):
    """What is decided before a socket is opened."""

    def test_a_switch_that_is_off_asks_nothing(self):
        """The first of the plan's three agent-checkable criteria.

        Off is off: not fetched and then discarded, not asked and ignored --
        nothing leaves the machine.
        """
        api = self.api()
        SETTINGS.set_string("sgdb-key", _KEY)
        SETTINGS.set_boolean("sgdb", value=False)

        game = self.game()

        self.assertFalse(sgdb.enabled())
        self.assertFalse(sgdb.wanted(game))

        sgdb.update_async(game)
        self.assertEqual(api.requests, [])

    def test_no_key_is_the_same_as_switched_off(self):
        """A switch with nothing behind it would only collect 401s."""
        api = self.api()
        SETTINGS.set_boolean("sgdb", value=True)

        self.assertFalse(sgdb.enabled())

        sgdb.update_async(self.game())
        self.assertEqual(api.requests, [])

    def test_a_cover_on_disk_is_not_replaced(self):
        """The third criterion, and the one that protects the user's own file.

        A cover in `covers/` is either one they chose or one this fetched
        earlier. Downloading over either would be an undo nobody asked for.
        """
        api = self.api()
        self.configure(**{"sgdb-prefer": False})
        fixtures.image(fixtures.covers_dir() / "steam_440.tiff")

        game = self.game()

        self.assertFalse(sgdb.wanted(game))

        sgdb.update_async(game)
        self.assertEqual(api.requests, [])

    def test_a_cover_on_disk_survives_prefer_as_well(self):
        """`sgdb-prefer` is about a launcher's artwork, not the user's.

        v2.x could not tell the two apart, because it wrote both to the same
        directory. Here only the user's and this module's own end up there,
        so the setting does not reach them.
        """
        self.api()
        self.configure(**{"sgdb-prefer": True})
        fixtures.image(fixtures.covers_dir() / "steam_440.tiff")

        self.assertFalse(sgdb.wanted(self.game()))

    def test_a_blacklisted_game_is_left_alone(self):
        """Blacklisted is the user saying they do not want this game at all."""
        self.api()
        self.configure()

        self.assertFalse(sgdb.wanted(self.game(blacklisted=True)))

    def test_official_artwork_is_left_alone_unless_asked(self):
        """The whole of what `sgdb-prefer` decides.

        A game whose launcher supplied a capsule already looks right; going
        over it is opt-in, which is what "Prefer Over Official Images" says.
        """
        self.api()
        self.configure(**{"sgdb-prefer": False})

        official = self.game(cover=cover.from_image(Image.new("RGB", _SIZE, "red")))

        self.assertFalse(sgdb.wanted(official))

        SETTINGS.set_boolean("sgdb-prefer", value=True)
        self.assertTrue(sgdb.wanted(official))

    def test_a_launcher_icon_does_not_count_as_artwork(self):
        """The other half of what "Download Missing Covers" has to mean.

        `sources/desktop.py` and `sources/waydroid.py` have only an app icon,
        and `cover.from_icon` puts it on a colour wash so the grid has
        something to show. That is a stand-in this app drew, not artwork -- so
        it is exactly the game the setting is for, and it must be looked up
        without `sgdb-prefer` and without reaching over a real capsule.
        """
        self.api()
        self.configure(**{"sgdb-prefer": False})

        placeholder = cover.from_image(Image.new("RGB", _SIZE, "grey"))

        self.assertTrue(sgdb.wanted(self.game(cover=placeholder, cover_is_icon=True)))
        self.assertFalse(sgdb.wanted(self.game(cover=placeholder, cover_is_icon=False)))

    def test_a_fetched_cover_stops_being_a_stand_in(self):
        """What replaced the icon is artwork, and the flag has to say so."""
        self.api()
        self.configure()

        game = self.game(
            cover=cover.from_image(Image.new("RGB", _SIZE, "grey")),
            cover_is_icon=True,
        )

        fetching = sgdb._update(game, _KEY, animated=False)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        asyncio.run(fetching)

        self.assertFalse(game.cover_is_icon)
        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())


class TestFetch(_SgdbTestCase):
    """What comes back over the wire, and what is done with it."""

    def test_a_game_with_no_artwork_gets_a_cover(self):
        """Search, then grid, then a file in `covers/` -- the whole path."""
        api = self.api()

        self.assertIsNotNone(sgdb.fetch("steam_440", "Fixture Game", _KEY))

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertEqual(len(api.searches()), 1)
        self.assertEqual(len(api.grids()), 1)

    def test_every_request_says_who_is_calling(self):
        """A request with no user agent of its own never reaches the API.

        steamgriddb.com sits behind a filter that answers
        `Python-urllib/<version>` -- what `urlopen` sends when nothing sets one
        -- with 403, before the API is consulted at all. So the failure is not
        a bad key and not an unknown game: it is every call, for everyone,
        forbidden. A local server answers whatever it is sent, which is exactly
        why this has to be asserted rather than observed.
        """
        api = self.api()

        self.assertIsNotNone(sgdb.fetch("steam_440", "Fixture Game", _KEY))

        # Search, grid, and the image download -- the last one goes through
        # `cover.image_at_url`, which has the same filter in front of it.
        self.assertEqual(len(api.agents), 3)

        for agent in api.agents:
            self.assertIsNotNone(agent)
            self.assertIn("Cartridges", str(agent))
            self.assertNotIn("Python-urllib", str(agent))

    def test_a_name_with_a_slash_in_it_still_reaches_the_endpoint(self):
        """A game called `Hack/Slash` must not become a different URL path."""
        api = self.api()

        self.assertIsNotNone(sgdb.fetch("steam_440", "Hack/Slash: A Game", _KEY))
        self.assertEqual(len(api.searches()), 1)
        self.assertNotIn("Hack/Slash", api.searches()[0])

    def test_an_animated_grid_is_asked_for_first_and_stored_as_a_gif(self):
        """`sgdb-animated`, and the `.gif`/`.tiff` convention v2.x set."""
        api = self.api(animated=True)

        self.assertIsNotNone(
            sgdb.fetch("steam_440", "Fixture Game", _KEY, animated=True)
        )

        self.assertTrue((fixtures.covers_dir() / "steam_440.gif").is_file())
        self.assertFalse((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertIn("types=animated", api.grids()[0])

    def test_a_game_with_no_animated_grid_still_gets_a_still_one(self):
        """Animated *first*, not animated only.

        Asking for an animation a game does not have and then storing nothing
        would make the setting cost covers rather than improve them.
        """
        api = self.api(animated=False, still=True)

        self.assertIsNotNone(
            sgdb.fetch("steam_440", "Fixture Game", _KEY, animated=True)
        )

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertEqual(len(api.grids()), 2)
        self.assertIn("types=animated", api.grids()[0])
        self.assertNotIn("types=animated", api.grids()[1])

    def test_a_game_steamgriddb_has_never_heard_of_gets_nothing(self):
        """Quietly. Most libraries have a few, and none of them are a problem."""
        self.api(known=False)

        self.assertIsNone(sgdb.fetch("steam_440", "Fixture Game", _KEY))

        self.assertFalse(fixtures.covers_dir().exists())
        self.assertEqual(errors.drain(), [])

    def test_a_game_with_no_grid_of_the_right_shape_gets_nothing(self):
        """Known to SteamGridDB, and with no 600x900 art to offer."""
        self.api(still=False)

        self.assertIsNone(sgdb.fetch("steam_440", "Fixture Game", _KEY))

        self.assertFalse(fixtures.covers_dir().exists())
        self.assertEqual(errors.drain(), [])


class TestRefusedKey(_SgdbTestCase):
    """The one failure the user is told about."""

    def test_a_refused_key_is_reported_once_however_many_games_wait_on_it(self):
        """The second of the plan's criteria, and what stops a 401 storm.

        A library's worth of games all carry the same bad key. One message,
        and one request -- the rest never leave, because a service that has
        already said no is not worth asking again.
        """
        api = self.api(key="a-different-key")

        for number in range(3):
            self.assertIsNone(sgdb.fetch(f"steam_{number}", f"Game {number}", _KEY))

        queued = errors.drain()

        self.assertEqual(len(queued), 1)
        self.assertIn("SteamGridDB", queued[0].title)
        self.assertEqual(len(api.requests), 1)

    def test_the_key_itself_is_not_in_what_the_user_is_shown(self):
        """It is a credential; a dialog is not where one belongs."""
        self.api(key="a-different-key")

        sgdb.fetch("steam_440", "Fixture Game", _KEY)
        error = errors.drain()[0]

        self.assertNotIn(_KEY, error.title)
        self.assertNotIn(_KEY, error.subtitle)

    def test_a_corrected_key_is_tried_again_without_being_told(self):
        """Latched by key, not by module.

        Typing a new one in preferences is a key that was never refused, so
        nothing has to notice the change and reset anything.
        """
        api = self.api(key="the-real-key")

        self.assertIsNone(sgdb.fetch("steam_440", "Fixture Game", _KEY))
        self.assertIsNotNone(sgdb.fetch("steam_440", "Fixture Game", "the-real-key"))

        self.assertTrue((fixtures.covers_dir() / "steam_440.tiff").is_file())
        self.assertEqual(len(api.searches()), 2)

    def test_forgetting_lets_the_same_key_be_tried_again(self):
        """A new session is one of these, and so is a service that was down."""
        api = self.api(key="a-different-key")

        sgdb.fetch("steam_440", "Fixture Game", _KEY)
        self.assertEqual(len(api.requests), 1)

        sgdb.fetch("steam_440", "Fixture Game", _KEY)
        self.assertEqual(len(api.requests), 1)

        sgdb.forget()
        sgdb.fetch("steam_440", "Fixture Game", _KEY)
        self.assertEqual(len(api.requests), 2)
