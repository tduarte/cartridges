# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 kramo
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import asyncio
import logging
from collections import defaultdict
from http.client import HTTPException
from io import BytesIO
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.request import Request, urlopen

import PIL
from gi.repository import Gdk, Gio, GLib, GObject
from PIL import Image, ImageChops, ImageSequence

from . import DATA_DIR, USER_AGENT
from .games import file_stem

if TYPE_CHECKING:
    from .games import Game

COVERS_DIR = DATA_DIR / "covers"

WIDTH = 200
HEIGHT = 300
# What to ask the icon theme for. Larger than a cover needs: the theme answers
# with the closest size it has, and asking small settles for a 32px launcher
# shortcut icon when a 512px one is sitting next to it.
ICON_SIZE = 512

# The icon is scaled down to four pixels to find the colours behind it, then the
# icon itself is drawn back over them at this fraction of the cover.
_WASH_SIZE = (2, 2)
_ICON_SCALE = 0.7

# Animated first: a game has one cover, and if both variants somehow exist the
# one the user most recently set is the one that answers.
_SUFFIXES = (".gif", ".tiff")

# What v2.x wrote, and what `search-provider/` will read. Not a detail to change
# casually.
_ANIMATED, _STILL = _SUFFIXES

# Four times the size a cover is ever drawn at, which is generous for any display
# and still bounds what an image dropped straight off a camera costs. The aspect
# ratio is untouched -- the display layer decides how to fit it.
MAX_SIZE = (WIDTH * 4, HEIGHT * 4)

_FRAME_DURATION = 100

_logger = logging.getLogger(__name__)


class _PILPaintable(GObject.Object, Gdk.Paintable):
    def __init__(self, im: Image.Image):
        super().__init__()

        self.im = im
        self.needs_update = True
        self.flags = Gdk.PaintableFlags.STATIC_SIZE
        self.frames = defaultdict(
            lambda: Gdk.MemoryTexture.new(
                self.im.width,
                self.im.height,
                Gdk.MemoryFormat.R8G8B8A8,
                GLib.Bytes.new(self.im.convert("RGBA").tobytes()),
                self.im.width * 4,
            )
        )

        if not getattr(self.im, "is_animated", False):
            self.needs_update = False
            self.flags |= Gdk.PaintableFlags.STATIC_CONTENTS

    def do_get_current_image(self) -> Gdk.Paintable:
        return self.frames[self.im.tell()]

    def do_get_intrinsic_height(self) -> int:
        return self.im.height

    def do_get_intrinsic_width(self) -> int:
        return self.im.width

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return self.flags

    def do_snapshot(self, snapshot: Gdk.Snapshot, width: int, height: int):
        self.do_get_current_image().snapshot(snapshot, width, height)
        if self.needs_update:
            self.needs_update = False
            GLib.timeout_add(self.im.info.get("duration", 100), self.update_frame)

    def update_frame(self):
        try:
            self.im.seek(self.im.tell() + 1)
        except EOFError:
            self.im.seek(0)

        self.needs_update = True
        self.invalidate_contents()


def at_path(path: PathLike[str] | str) -> Gdk.Paintable | None:
    """Load the cover at `path`."""
    try:
        return from_image(Image.open(path))
    except (FileNotFoundError, PIL.UnidentifiedImageError):
        return None


def at_url(url: str, timeout: float | None = None) -> Gdk.Paintable | None:
    """Load the cover at the remote `url`."""
    image = image_at_url(url, timeout)
    return from_image(image) if image else None


def image_at_url(url: str, timeout: float | None = None) -> Image.Image | None:
    """Download the image at the remote `url`, if it is one.

    Separate from `at_url` because a cover that is going to be kept needs the
    image itself: `save()` takes one of those, and a `Gdk.Paintable` cannot be
    turned back into one.
    """
    # Named rather than left as `Python-urllib/<version>`, which the filter in
    # front of steamgriddb.com's CDN answers with 403. Every host this reaches
    # is somebody else's, so say who is calling.
    request = Request(url, headers={"User-Agent": USER_AGENT})

    with urlopen(request, timeout=timeout) as response:  # TODO: Rate limiting?
        contents = response.read()

    try:
        return Image.open(BytesIO(contents))
    except PIL.UnidentifiedImageError:
        return None


def _premultiplied(im: Image.Image) -> Image.Image:
    # Scaling RGBA in PIL averages the colour of fully transparent pixels along
    # with the rest, and a transparent pixel's colour is whatever the encoder
    # left there. An icon is mostly transparent margin, so without this the wash
    # comes out of that garbage rather than out of the icon.
    red, green, blue, alpha = im.split()
    return Image.merge(
        "RGBA",
        (
            ImageChops.multiply(red, alpha),
            ImageChops.multiply(green, alpha),
            ImageChops.multiply(blue, alpha),
            alpha,
        ),
    )


def from_image(im: Image.Image) -> Gdk.Paintable:
    """Show an already-open image as a cover."""
    return _PILPaintable(im)


def for_game(game_id: str) -> Gdk.Paintable | None:
    """Load the cover the user set for `game_id`, if they set one."""
    path = _stored_path(game_id)
    return at_path(path) if path else None


def save(game_id: str, im: Image.Image) -> Path:
    """Store `im` as the cover for `game_id`, replacing any it already has."""
    animated = getattr(im, "is_animated", False)
    path = _path(game_id, _ANIMATED if animated else _STILL)

    COVERS_DIR.mkdir(parents=True, exist_ok=True)

    if animated:
        frames: list[Image.Image] = []
        durations: list[int] = []

        # `ImageSequence.Iterator` yields the same object seeked to each frame,
        # so the frame has to be copied -- which `convert` does -- and its
        # duration read, before the next `next()`.
        for frame in ImageSequence.Iterator(im):
            durations.append(frame.info.get("duration", _FRAME_DURATION))
            frames.append(_fit(frame.convert("RGBA")))

        frames[0].save(
            path,
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=im.info.get("loop", 0),
            disposal=2,
        )
    else:
        # LZW, not the default: a TIFF is otherwise uncompressed, and a cover
        # the user picked at full resolution would be tens of megabytes.
        _fit(im.convert("RGBA")).save(path, compression="tiff_lzw")

    # The other variant would answer first on the next lookup.
    for other in _paths(game_id):
        if other != path:
            other.unlink(missing_ok=True)

    _logger.info("Stored a cover for %s at %s", game_id, path.name)
    return path


def convert(path: PathLike[str] | str) -> Image.Image | None:
    """Open the image at `path`, whatever format it happens to be in.

    `None` if it is not an image at all. The file came from a file chooser or a
    drop, so that is a thing users do, not an error.
    """
    try:
        return Image.open(path)
    except PIL.UnidentifiedImageError:
        pass
    except FileNotFoundError:
        # Not worth a traceback. Sources ask for icons speculatively -- every
        # Waydroid app is asked for one and not all of them have one -- so this
        # is a normal answer, not a failure to read something that is there.
        _logger.debug("No image at %s", path)
        return None
    except OSError:
        _logger.exception("Could not read %s", path)
        return None

    try:
        # GDK loads several formats PIL does not -- SVG above all, which is what
        # most icon themes and a fair number of downloads are. Going through a
        # texture is the only way to reach them.
        texture = Gdk.Texture.new_from_filename(str(path))
    except GLib.Error:
        _logger.info("Neither PIL nor GDK could open %s as an image", path)
        return None

    # An empty `GBytes` reads back as `None`, which a texture has no business
    # producing -- but the alternative is a crash on whatever file provoked it.
    if not (data := texture.save_to_tiff_bytes().get_data()):
        _logger.warning("GDK opened %s but returned nothing", path)
        return None

    return Image.open(BytesIO(data))


def exists(game_id: str) -> bool:
    """Whether the user has set a cover for `game_id`."""
    return _stored_path(game_id) is not None


def remove(game_id: str):
    """Delete the cover the user set for `game_id`, if they set one."""
    for path in _paths(game_id):
        path.unlink(missing_ok=True)


class Downloads(GObject.Object):
    """How many covers are on their way, for something to draw a bar with.

    A module-level object rather than something the window owns, because the
    fetches are started from the scan and the scan has no window -- the same
    reason `sources.model` lives where it does. Both async cover paths report
    here: `update_async` below for the artwork itch and Legendary publish, and
    `sgdb.update_async` for a lookup.

    Counting rather than pulsing: a library's worth of covers is a known
    number, and 292 MB of animated grids is long enough that "something is
    happening" is not an answer to "how much longer".
    """

    __gtype_name__ = __qualname__

    # Whether to show anything at all. Not `fraction > 0`: the first download
    # of a batch has a fraction of zero and is very much in progress.
    active = GObject.Property(type=bool, default=False)
    fraction = GObject.Property(type=float, default=0.0)

    def __init__(self):
        super().__init__()

        self._done = 0
        self._total = 0

    def started(self):
        """Count one more cover on its way. Main loop only."""
        self._total += 1
        self._update()

    def finished(self):
        """Count one that arrived, or gave up. Main loop only."""
        self._done += 1

        # A scan that finishes while another is still running would otherwise
        # leave the bar part-full forever. Whoever is last resets it.
        if self._done >= self._total:
            self._done = self._total = 0

        self._update()

    def reset(self):
        """Forget everything in flight. For tests, and for `reset()`."""
        self._done = self._total = 0
        self._update()

    def _update(self):
        self.fraction = self._done / self._total if self._total else 0.0
        self.active = bool(self._total)


downloads = Downloads()


def update_async(game: "Game", url: str):
    """Fetch `url` off the main loop and make it `game`'s cover.

    Does nothing if the user has set their own. The fetch lands well after the
    scan that would have applied theirs, so without this it would quietly
    replace their choice a second later.
    """
    if exists(game.game_id):
        return

    if not (app := Gio.Application.get_default()):
        # No main loop to run the task on: a source driven from the command line
        # or a test, rather than the app.
        _logger.debug("No application to fetch %s on", url)
        return

    downloads.started()
    app.create_asyncio_task(_fetch(game, url))


async def _fetch(game: "Game", url: str):
    try:
        game.cover = await asyncio.to_thread(at_url, url)
    except (OSError, HTTPException) as error:
        # Offline, or the other end is. The game keeps whatever cover it has,
        # and the next scan asks again. Caught here because nothing awaits
        # this task: left alone, the failure is asyncio's to report, as an
        # error with a traceback, once per game, when the app exits.
        _logger.warning("Could not fetch %s: %s", url, error)
    finally:
        # In a `finally` because a fetch that raises is still a fetch that
        # stopped, and a bar that never empties is worse than no bar.
        downloads.finished()


def _fit(im: Image.Image) -> Image.Image:
    if im.width <= MAX_SIZE[0] and im.height <= MAX_SIZE[1]:
        return im

    im.thumbnail(MAX_SIZE)
    return im


def _stored_path(game_id: str) -> Path | None:
    return next((path for path in _paths(game_id) if path.is_file()), None)


def _paths(game_id: str) -> tuple[Path, ...]:
    return tuple(_path(game_id, suffix) for suffix in _SUFFIXES)


def _path(game_id: str, suffix: str) -> Path:
    # The same derivation games use, so an id that is not a usable file name
    # cannot escape this directory either.
    return COVERS_DIR / f"{file_stem(game_id)}{suffix}"


def from_icon(path: PathLike[str] | str) -> Gdk.Paintable | None:
    """Show the icon at `path` as a cover, over a wash of its own colours."""
    image = composite_icon(path)
    return from_image(image) if image else None


def composite_icon(path: PathLike[str] | str) -> Image.Image | None:
    """Compose the icon at `path` into a cover, over a wash of its own colours.

    `None` if it is not an image -- a source hands over whatever its icon theme
    resolved a name to, which is not always a file this can read.
    """
    if not (icon := convert(path)):
        return None

    icon = icon.convert("RGBA")

    # The icon reduced to four pixels and stretched back out. It is a crude
    # dominant-colour extractor and it is what v2.x did, which is why a
    # launcher's tile read as coloured there and as a small picture on a flat
    # plate here: the grid draws no backdrop of its own, and the blurred one on
    # the details page has nothing to do with this.
    wash = (
        _premultiplied(icon)
        .resize(_WASH_SIZE, Image.Resampling.BILINEAR)
        # Opaque from here: coverage has already weighted the colour, so a
        # mostly-transparent icon washes toward black rather than letting the
        # card show through a background that is supposed to be one.
        .convert("RGB")
        .resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
        .convert("RGBA")
    )

    # Fit rather than fill, and leave a margin: an icon is not cover art, and
    # cropping one to a 2:3 card would cut its edges off.
    scale = _ICON_SCALE * min(WIDTH / icon.width, HEIGHT / icon.height)
    size = round(icon.width * scale), round(icon.height * scale)
    wash.alpha_composite(
        icon.resize(size, Image.Resampling.LANCZOS),
        ((WIDTH - size[0]) // 2, (HEIGHT - size[1]) // 2),
    )

    return wash
