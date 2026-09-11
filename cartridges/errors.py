# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023 Geoffrey Coulaud
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Errors that are worth showing to the user.

Anything else belongs in the log. Raise a `FriendlyError` only when the user can
act on it -- a launcher's data is unreadable, a game has no emulator core
selected -- and phrase it for someone who has never seen the code.
"""

import logging

_logger = logging.getLogger(__name__)

_pending: list["FriendlyError"] = []


class FriendlyError(Exception):
    """An error carrying a message meant for the user."""

    def __init__(self, title: str, subtitle: str = ""):
        super().__init__(f"{title} {subtitle}".strip())

        self.title = title
        self.subtitle = subtitle


def queue(error: FriendlyError):
    """Hold `error` until there is a window to show it in.

    `sources.load()` runs in `do_startup`, before `do_activate` has created a
    window, so the errors it produces have nowhere to go yet.
    """
    _logger.warning("Queued for the user: %s", error)
    _pending.append(error)


def drain() -> list[FriendlyError]:
    """Take every queued error, leaving the queue empty."""
    pending = _pending.copy()
    _pending.clear()
    return pending
