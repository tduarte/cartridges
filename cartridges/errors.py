# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023 Geoffrey Coulaud
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Errors that are worth showing to the user.

Anything else belongs in the log. Raise a `FriendlyError` only when the user can
act on it -- a launcher's data is unreadable, a game has no emulator core
selected -- and phrase it for someone who has never seen the code.
"""

import logging
from collections.abc import Callable

from gi.repository import GLib

_logger = logging.getLogger(__name__)

_pending: list["FriendlyError"] = []

# Whoever is currently able to show one. A list rather than a slot so that
# registering and unregistering are both plain calls, and so that no error is
# ever handed to a window that has since been destroyed.
_listeners: list[Callable[["FriendlyError"], None]] = []


class FriendlyError(Exception):
    """An error carrying a message meant for the user."""

    def __init__(self, title: str, subtitle: str = ""):
        super().__init__(f"{title} {subtitle}".strip())

        self.title = title
        self.subtitle = subtitle


def queue(error: FriendlyError):
    """Show `error` to the user, as soon as there is somewhere to show it.

    `sources.load()` runs in `do_startup`, before `do_activate` has made a
    window, so what it produces waits there for `drain()`. Everything after
    that -- a refresh the user asked for, a cover fetch landing a minute into
    the session -- does have a window, and holding those for a drain that has
    already happened would mean never showing them at all.

    Safe to call from a worker thread: the handing over is an idle callback, so
    it happens on the main loop whichever thread queued it.
    """
    _logger.warning("Queued for the user: %s", error)
    _pending.append(error)
    GLib.idle_add(_deliver)


def drain() -> list[FriendlyError]:
    """Take every queued error, leaving the queue empty."""
    pending = _pending.copy()
    _pending.clear()
    return pending


def listen(report: Callable[[FriendlyError], None]):
    """Have errors handed to `report` from now on, rather than held."""
    _listeners.append(report)


def unlisten(report: Callable[[FriendlyError], None]):
    """Stop handing errors to `report`."""
    if report in _listeners:
        _listeners.remove(report)


def _deliver() -> bool:
    # The most recent listener, which is the window the user is looking at.
    # Nothing here is lost if there is none: the errors stay queued for the
    # `drain()` in `do_activate`.
    if _listeners:
        for error in drain():
            _listeners[-1](error)

    return GLib.SOURCE_REMOVE
