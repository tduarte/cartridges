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

from gi.events import GLibEventLoopPolicy
from gi.repository import Gio

from cartridges.application import Application
from cartridges.config import APP_ID
from cartridges.ui.window import Window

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
        window.destroy()
    except Exception as error:  # noqa: BLE001
        _failures.append(error)
        traceback.print_exc()

    app.quit()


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
