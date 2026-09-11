# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2025-2026 kramo

import logging
from gettext import gettext as _
from typing import Any, cast, override

from gi.repository import Adw, Gio, GLib

from . import collections, errors, games, log, sources
from .config import APP_ID, PREFIX
from .games import Game
from .ui import PRIMARY_KEY
from .ui.preferences import Preferences
from .ui.window import Window

_logger = logging.getLogger(__name__)

_STRING = GLib.VariantType("s")

# What the GNOME Shell search provider calls back into. `--launch` is answered
# without ever starting the app; `--search` needs the window, so it goes to the
# running instance when there is one -- which is why this handles its own
# command line rather than only its local options.
_OPTIONS = (
    (
        "launch",
        "l",
        GLib.OptionArg.STRING,
        _("Play a game and exit"),
        _("GAME_ID"),
    ),
    (
        "search",
        "s",
        GLib.OptionArg.STRING,
        _("Open the library with a search already entered"),
        _("TERMS"),
    ),
)


class Application(Adw.Application):
    """The main application."""

    __gtype_name__ = __qualname__

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        # Added to whatever the caller asked for rather than passed in, so a
        # `flags=` of its own -- `tests/smoke_window.py` wants `NON_UNIQUE` --
        # is not a `TypeError`.
        self.props.flags |= Gio.ApplicationFlags.HANDLES_COMMAND_LINE

        for name, short, arg, description, argument in _OPTIONS:
            self.add_main_option(
                name, ord(short), GLib.OptionFlags.NONE, arg, description, argument
            )

    @override
    def do_startup(self):
        # First, so that everything below it can report what it did.
        log.setup()

        Adw.Application.do_startup(self)
        self.props.style_manager.props.color_scheme = Adw.ColorScheme.PREFER_DARK

        self.add_action_entries((
            ("about", lambda *_: self._present_about_dialog()),
            ("preferences", lambda *_: Preferences().present(self.props.active_window)),
            ("quit", lambda *_: self.quit()),
        ))
        self.set_accels_for_action("app.quit", (f"{PRIMARY_KEY}q",))
        self.set_accels_for_action("app.preferences", (f"{PRIMARY_KEY}comma",))

        sources.load()
        collections.load()

    @override
    def do_activate(self):
        window = cast(Window | None, self.props.active_window) or Window(
            application=self
        )
        window.present()

        # `sources.load()` ran in `do_startup`, with nowhere to put an error the
        # user should see.
        for error in errors.drain():
            window.send_error(error)

    @override
    def do_handle_local_options(self, options: GLib.VariantDict) -> int:
        """Play a game named on the command line, without starting the app.

        Deliberately answered here rather than in `do_command_line`: this is
        what the search provider spawns for every result the user activates,
        and going through the app would mean scanning every launcher on disk
        before running a single command. Returning a code stops the launch.
        """
        if not (ident := options.lookup_value("launch", _STRING)):
            return -1

        log.setup()

        if not (data := games.stored().get(ident.get_string())):
            _logger.warning("No stored game called %r", ident.get_string())
            return 1

        try:
            game = Game.from_data(data)
        except TypeError:
            _logger.warning("Cannot read the stored %r", ident.get_string())
            return 1

        game.play()

        return 0

    @override
    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        """Present the library, with a search already entered if one was asked for."""
        self.activate()

        terms = command_line.get_options_dict().lookup_value("search", _STRING)
        window = cast(Window | None, self.props.active_window)

        if terms and window:
            # Through the entry rather than `search_text` directly: the entry is
            # always on screen here, and driving it is what keeps what the
            # filter matches and what the user can see saying the same thing.
            window.search_entry.props.text = terms.get_string()

        return 0

    def _present_about_dialog(self):
        about = Adw.AboutDialog(appdata_resource_path=f"{PREFIX}/{APP_ID}.metainfo.xml")
        about.props.debug_info = log.debug_info()

        # Translators: Replace "translator-credits" with your name/username,
        # and optionally a URL or an email in <user@example.org> format.
        about.props.translator_credits = _("translator-credits")
        about.present(self.props.active_window)
