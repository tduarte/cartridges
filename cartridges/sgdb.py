# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2022-2023 kramo
# SPDX-FileCopyrightText: Copyright 2023 Geoffrey Coulaud
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Cover art from SteamGridDB.

Top level rather than under `sources/`, where `pkgutil.iter_modules` would
import it as a plugin and then fail it against the Protocol. It is not a
source: it runs *after* one, over the games a source has already said it has.

Nothing here can make a game disappear, and that is structural rather than
careful. `fetch()` never raises, it runs after the scan rather than inside it,
and the most it does is write a file into `covers/`. v2.x fetched cover art
from inside the import pipeline, which is what made archived issue #411 --
"some games disappear when using SteamGridDB with animated images" -- possible
there at all.
"""

import asyncio
import hashlib
import json
import logging
from gettext import gettext as _
from typing import TYPE_CHECKING, Any, cast
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from gi.repository import Gdk, Gio

from . import SETTINGS, USER_AGENT, cover, errors
from .errors import FriendlyError

if TYPE_CHECKING:
    from .games import Game

BASE_URL = "https://www.steamgriddb.com/api/v2/"

# 2:3, the shape every storefront uses for a vertical capsule and the shape
# `ui/cover.py` draws. Asking for it is what keeps a wide banner out of a grid
# of portrait cards.
_DIMENSIONS = "600x900"

_TIMEOUT = 10

# How many of these may be in flight at once. A library of several hundred
# games would otherwise open several hundred sockets in the same tick, against
# a third-party service doing us a favour.
_CONCURRENCY = 4

_UNAUTHORIZED = 401
_NOT_FOUND = 404

_logger = logging.getLogger(__name__)

_semaphore = asyncio.Semaphore(_CONCURRENCY)

# The keys the API has already refused, held as digests rather than as keys:
# this is a credential, and a module-level set that could turn up in a
# traceback is no place for one. Latching earns its keep twice -- the user
# hears about a bad key once rather than once per game, and a library's worth
# of requests is not sent to a service that has already said no. Keyed by the
# key itself, so correcting it in preferences is enough to be tried again.
_rejected: set[str] = set()


class SgdbError(Exception):
    """Something SteamGridDB would not or could not answer."""


class SgdbAuthError(SgdbError):
    """The API key was refused. The only one of these the user is told about."""


class SgdbGameNotFoundError(SgdbError):
    """SteamGridDB has never heard of the game."""


class SgdbNoImageError(SgdbError):
    """SteamGridDB knows the game and has no cover of the right shape."""


def enabled() -> bool:
    """Whether cover art should be fetched at all.

    A switch that is on with no key behind it is off: there is nothing to
    authenticate with, so every request would come straight back as a 401.
    """
    return bool(SETTINGS.get_boolean("sgdb") and _key())


def wanted(game: "Game") -> bool:
    """Whether `game` is one to go looking for cover art for.

    Never for a blacklisted game, and never over a cover already on disk --
    that file is either one the user chose or one this fetched earlier, and
    replacing either would be a download that undoes something.

    A cover this app drew rather than one anybody made counts as no cover:
    `sources/desktop.py` and `sources/waydroid.py` have only a launcher icon
    to go on, and `cover.from_icon` puts it on a colour wash so the grid has
    something to show. "Download Missing Covers" means that game, more than it
    means any other.

    `sgdb-prefer` decides the only case left: a game whose launcher supplied
    real artwork of its own. Off, that artwork is left alone. This is narrower
    than v2.x, which reached for SteamGridDB over covers on disk as well -- but
    there *every* cover was on disk, the launcher's included, so the setting
    could not tell a user's choice from a Steam capsule. Here it can, and
    "Prefer Over Official Images" is read as exactly what it says.
    """
    if not enabled() or game.blacklisted:
        return False

    if cover.exists(game.game_id):
        return False

    if game.cover is None or game.cover_is_icon:
        return True

    return SETTINGS.get_boolean("sgdb-prefer")


def update_async(game: "Game"):
    """Fetch cover art for `game` off the main loop, if it wants any."""
    if not wanted(game):
        return

    if not (app := Gio.Application.get_default()):
        # No main loop to run the fetch on: a source driven from the command
        # line or a test, rather than from the app.
        _logger.debug("No application to fetch art for %s on", game.game_id)
        return

    # Read here rather than in the worker. GSettings belongs to the main loop,
    # and the fewer places that handle the key, the better.
    cover.downloads.started()
    app.create_asyncio_task(
        _update(game, _key(), animated=SETTINGS.get_boolean("sgdb-animated"))
    )


def fetch(
    game_id: str, name: str, key: str, *, animated: bool = False
) -> Gdk.Paintable | None:
    """Find cover art for `name`, store it as `game_id`'s cover, and return it.

    Blocking, and it never raises. A game SteamGridDB has never heard of, one
    it has no portrait grid for, a service having a bad afternoon -- none of
    those are the user's problem and none are worth interrupting a scan over,
    so they go to the log. The single exception is a key the API refuses,
    which the user has to fix and so hears about once.
    """
    if not key or _digest(key) in _rejected:
        return None

    try:
        image = cover.image_at_url(
            _grid(_search(name, key), key, animated=animated), _TIMEOUT
        )
    except SgdbAuthError:
        _reject(key)
        return None
    except (SgdbError, OSError, ValueError):
        _logger.info("No SteamGridDB cover for %r", name)
        return None

    if image is None:
        _logger.info("SteamGridDB served %r something that is not an image", name)
        return None

    try:
        cover.save(game_id, image)
    except (OSError, ValueError):
        _logger.exception("Could not store the SteamGridDB cover for %s", game_id)
        return None

    return cover.for_game(game_id)


def forget():
    """Give a key the API refused another chance.

    Correcting it in preferences needs no help -- a different key has a
    different digest, so it is not latched to begin with. This is for the same
    key being worth another try: a new session, or a service that was down.
    """
    _rejected.clear()


async def _update(game: "Game", key: str, *, animated: bool):
    try:
        async with _semaphore:
            paintable = await asyncio.to_thread(
                fetch, game.game_id, game.name, key, animated=animated
            )

        # Back on the main loop before the property is touched. Everything
        # holding this game is a widget, and widgets are not to be notified
        # from a thread.
        if paintable:
            game.cover, game.cover_is_icon = paintable, False
    finally:
        # Counted whatever happened. `fetch` never raises, but a cancelled task
        # would otherwise leave the bar short by one forever.
        cover.downloads.finished()


def _search(name: str, key: str) -> int:
    """Find the SteamGridDB id of the game called `name`."""
    results = _get(f"search/autocomplete/{quote(name, safe='')}", key).get("data")

    if not isinstance(results, list):
        raise SgdbGameNotFoundError(name)

    first = cast(list[Any], results)[0] if results else None

    if not isinstance(first, dict) or not isinstance(
        ident := cast(dict[str, Any], first).get("id"), int
    ):
        raise SgdbGameNotFoundError(name)

    return ident


def _grid(sgdb_id: int, key: str, *, animated: bool) -> str:
    """Find a grid image for `sgdb_id`, preferring an animated one when asked.

    Animated *first* rather than animated only: a game with no animated grid
    should still come away with a cover.
    """
    if animated:
        try:
            return _grid_url(sgdb_id, key, animated=True)
        except SgdbNoImageError:
            _logger.debug("No animated grid for SteamGridDB game %s", sgdb_id)

    return _grid_url(sgdb_id, key, animated=False)


def _grid_url(sgdb_id: int, key: str, *, animated: bool) -> str:
    path = f"grids/game/{sgdb_id}?dimensions={_DIMENSIONS}"

    if animated:
        path += "&types=animated"

    grids = _get(path, key).get("data")

    if not isinstance(grids, list):
        raise SgdbNoImageError(sgdb_id)

    first = cast(list[Any], grids)[0] if grids else None

    if not isinstance(first, dict) or not isinstance(
        url := cast(dict[str, Any], first).get("url"), str
    ):
        raise SgdbNoImageError(sgdb_id)

    return url


def _get(path: str, key: str) -> dict[str, Any]:
    """Ask the API for `path`, and return the object it answered with."""
    # The key goes in a header, never in the URL. A query string is the part of
    # a request that ends up in logs and in proxies, and the line below prints
    # the path -- headers are not printed anywhere in this module.
    #
    # The user agent is not optional either. steamgriddb.com sits behind a
    # filter that answers `Python-urllib/<version>` with 403 before the API
    # sees the request, so without one every call fails as forbidden -- not as
    # a bad key, not as an unknown game, just forbidden, for everyone.
    request = Request(
        f"{BASE_URL}{path}",
        headers={"Authorization": f"Bearer {key}", "User-Agent": USER_AGENT},
    )
    _logger.debug("Asking SteamGridDB for %s", path)

    try:
        with urlopen(request, timeout=_TIMEOUT) as response:
            payload = json.load(response)
    except HTTPError as error:
        if error.code == _UNAUTHORIZED:
            raise SgdbAuthError(path) from error

        if error.code == _NOT_FOUND:
            raise SgdbGameNotFoundError(path) from error

        raise

    if not isinstance(payload, dict):
        msg = f"SteamGridDB answered {path} with something that is not an object"
        raise SgdbError(msg)

    return cast(dict[str, Any], payload)


def _reject(key: str):
    if (digest := _digest(key)) in _rejected:
        return

    _rejected.add(digest)
    errors.queue(
        FriendlyError(
            _("SteamGridDB refused the API key"),
            _(
                "Cover art will not be downloaded. Check the key in Preferences, "
                "then refresh the library."
            ),
        )
    )


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _key() -> str:
    # Never logged, and never put anywhere something might repr it.
    return SETTINGS.get_string("sgdb-key").strip()
