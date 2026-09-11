# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import sys
from typing import TYPE_CHECKING, cast

from gi.repository import Gio, Gtk

if TYPE_CHECKING:
    from .window import Window

PRIMARY_KEY = "<Meta>" if sys.platform.startswith("darwin") else "<Control>"


def active_window() -> "Window":
    """Find the window the user is looking at.

    The mutating operations in this package are module-level functions rather
    than methods, so this is how they reach the window they have to report
    into. Named for the property it reads, because `window` is also the module
    the class lives in.
    """
    app = cast(Gtk.Application, Gio.Application.get_default())

    return cast("Window", app.props.active_window)
