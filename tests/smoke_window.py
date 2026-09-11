# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Build the real `Window` once, through the real `Application`, then quit.

`--gapplication-service` runs `do_startup` but never `do_activate`, so it proves
nothing about the UI: a Blueprint that no longer matches its `Gtk.Template.Child`
declarations fails only when the template is instantiated. This runs that step
and nothing else -- the window is built and destroyed without being presented,
so the check needs a display but never flashes one up.

Run it through `tests/smoke.sh`, which supplies the isolated environment.
"""

import sys
import traceback
from typing import cast

from gi.events import GLibEventLoopPolicy
from gi.repository import Gio
from PIL import Image

from cartridges import sources
from cartridges.application import Application
from cartridges.config import APP_ID
from cartridges.games import Game
from cartridges.sources import imported
from cartridges.ui.cover import Cover
from cartridges.ui.sources import SourceSidebarItem
from cartridges.ui.window import Window

# The game `tests/smoke.sh` seeds before running this.
SEEDED = "imported_0"

_failures: list[BaseException] = []


def _probe(app: Application):
    # `do_activate` would present a window and keep the app alive; this replaces
    # it, so the emission has to stop before the default handler runs.
    app.stop_emission_by_name("activate")

    try:
        window = Window(application=app)
        if window.props.application is not app:
            msg = "window was not attached to the application"
            raise RuntimeError(msg)

        _check_library()
        _check_cover_preview(window)
        window.destroy()
    except Exception as error:  # noqa: BLE001
        _failures.append(error)
        traceback.print_exc()

    app.quit()


def _check_library():
    """Check the seeded game survived startup and the sidebar shows it."""
    source = sources.get(imported.ID)

    if SEEDED not in (idents := [game.game_id for game in source]):
        msg = f"{SEEDED} did not come back from the imported source: {idents}"
        raise RuntimeError(msg)

    # `SourceSidebarItem` binds its visibility to its filtered model's
    # `n-items`, which is why "Added" was invisible for everyone until games
    # were actually stored: there was never anything for it to hold.
    if not SourceSidebarItem(source).props.visible:
        msg = "the Added sidebar item is hidden with a game in the source"
        raise RuntimeError(msg)


def _check_cover_preview(window: Window):
    """Check the details page's cover follows what the user stages.

    The three branches of one Blueprint binding, which GtkBuilder only ever
    evaluates on a live template -- an untyped fallback in it compiles fine and
    then fails to build the whole page.
    """
    details = window.details
    details.game = _seeded()
    editable = details.game_editable
    preview = cast(Cover, details.cover_overlay.get_child())

    stored = preview.paintable
    if stored is None:
        msg = "the seeded cover never reached the details page"
        raise RuntimeError(msg)

    details.edit()

    with Image.new("RGB", (200, 300), "crimson") as image:
        editable.stage_cover(image)

        if preview.paintable is not editable.cover:
            msg = "a staged cover is not what the details page shows"
            raise RuntimeError(msg)

        editable.stage_cover_removal()

        # Not the stored cover: staging a removal has to read as "no cover",
        # and falling through to the game's own would show the very file the
        # user just asked to delete.
        if preview.paintable is not None:
            msg = "removing a cover left one on screen"
            raise RuntimeError(msg)

        editable.reset()

        if preview.paintable is not stored:
            msg = "cancelling an edit did not bring the stored cover back"
            raise RuntimeError(msg)


def _seeded() -> Game:
    return next(game for game in sources.get(imported.ID) if game.game_id == SEEDED)


def main() -> int:
    """Run the application far enough to build its window."""
    app = Application(
        application_id=APP_ID,
        # Otherwise a Cartridges already running on this display answers for us.
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    app.connect("activate", _probe)

    with GLibEventLoopPolicy():
        status = app.run([])

    if _failures:
        return 1
    return status


if __name__ == "__main__":
    sys.exit(main())
