# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2025 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import locale
import logging
from gettext import gettext as _
from gettext import ngettext
from typing import TYPE_CHECKING, Any, cast

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from cartridges import SETTINGS, STATE_SETTINGS, cover, sources
from cartridges.games import EDITABLE, Game
from cartridges.sources import imported

from . import active_window, closures

if TYPE_CHECKING:
    import subprocess

    from PIL import Image


_logger = logging.getLogger(__name__)

# Long enough for a shell to have failed, short enough to still be about this
# launch rather than the game quitting normally.
_LAUNCH_CHECK_DELAY = 500

_SORT_MODES = {
    "last_played": ("last-played", True),
    "a-z": ("name", False),
    "z-a": ("name", True),
    "newest": ("added", True),
    "oldest": ("added", False),
}


class GameActions(Gio.SimpleActionGroup):
    """Action group for game actions."""

    __gtype_name__ = __qualname__

    game = GObject.Property(type=Game)

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        self.add_action_entries((
            ("add", lambda *_: add()),
            ("details", lambda *_: details(self.game)),
            ("edit", lambda *_: edit(self.game)),
            ("play", lambda *_: play(self.game)),
            ("hide", lambda *_: hide(self.game)),
            ("unhide", lambda *_: unhide(self.game)),
            ("remove", lambda *_: remove(self.game)),
        ))

        game = Gtk.PropertyExpression.new(GameActions, None, "game")
        has_game = Gtk.ClosureExpression.new(bool, closures.bool_, (game,))
        hidden = Gtk.PropertyExpression.new(Game, game, "hidden")
        not_hidden = Gtk.ClosureExpression.new(bool, closures.not_, (hidden,))
        removed = Gtk.PropertyExpression.new(Game, game, "removed")
        not_removed = Gtk.ClosureExpression.new(bool, closures.not_, (removed,))
        false = Gtk.ConstantExpression.new_for_value(False)

        details_action = cast(Gio.SimpleAction, self.lookup_action("details"))
        edit_action = cast(Gio.SimpleAction, self.lookup_action("edit"))
        play_action = cast(Gio.SimpleAction, self.lookup_action("play"))
        hide_action = cast(Gio.SimpleAction, self.lookup_action("hide"))
        unhide_action = cast(Gio.SimpleAction, self.lookup_action("unhide"))
        remove_action = cast(Gio.SimpleAction, self.lookup_action("remove"))

        has_game.bind(details_action, "enabled", self)
        has_game.bind(edit_action, "enabled", self)
        has_game.bind(play_action, "enabled", self)
        Gtk.TryExpression.new((hidden, false)).bind(unhide_action, "enabled", self)
        Gtk.TryExpression.new((not_hidden, false)).bind(hide_action, "enabled", self)
        Gtk.TryExpression.new((not_removed, false)).bind(remove_action, "enabled", self)


class GameEditable(GObject.Object):
    """A helper object for editing a game."""

    __gtype_name__ = __qualname__

    game = GObject.Property(type=Game)

    valid = GObject.Property(type=bool, default=False)

    executable = GObject.Property(type=str)
    name = GObject.Property(type=str)
    developer = GObject.Property(type=str)

    # The cover the user picked while editing. It is `None` both before they
    # touch it and after they ask for it to be removed, so `cover_staged` is
    # what tells those two apart -- and what stops an untouched edit from
    # writing over a cover the user never mentioned.
    cover = GObject.Property(type=Gdk.Paintable)
    cover_staged = GObject.Property(type=bool, default=False)

    # Whether there is a cover to remove. A launcher's own artwork is not the
    # user's to delete: removing an override only lets it show through again,
    # so this is false until they have one of their own.
    removable = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        self._image: Image.Image | None = None

        executable = Gtk.PropertyExpression.new(GameEditable, None, "executable")
        name = Gtk.PropertyExpression.new(GameEditable, None, "name")
        valid = Gtk.ClosureExpression.new(bool, closures.all_, (executable, name))
        valid.bind(self, "valid", self)

        # A different game is a different edit. Without this the cover staged
        # for the last one is still on screen, and Apply would store it here.
        self.connect("notify::game", lambda *_: self.reset())

        # `game` may have arrived as a construct argument, before there was a
        # handler to notice it.
        self.reset()

    def stage_cover(self, image: "Image.Image"):
        """Show `image` as the game's cover, to be stored by `apply`."""
        self._image = image
        self.cover = cover.from_image(image)
        self.cover_staged = True
        self._update_removable()

    def stage_cover_removal(self):
        """Clear the game's cover, to be deleted by `apply`."""
        self._image = None
        self.cover = None
        self.cover_staged = True
        self._update_removable()

    def reset(self):
        """Discard any staged cover."""
        self._image = None
        self.cover = None
        self.cover_staged = False
        self._update_removable()

    def apply(self):
        """Apply the changes."""
        if not self.valid:
            return

        # Read before `self.game` moves: assigning it resets the staging state,
        # and a cover picked for a game being added is the whole point of it.
        image, staged = self._image, self.cover_staged

        if not self.game:
            self.game = imported.new()
            sources.get(imported.ID).append(self.game)

        game = cast(Game, self.game)
        renamed = game.name != self.name

        for name in EDITABLE:
            game.edit(name, self.get_property(name))

        if renamed:
            sorter.changed(Gtk.SorterChange.DIFFERENT)

        if staged:
            _apply_cover(game, image)

        game.save()
        self.reset()

    def _update_removable(self):
        self.removable = bool(self._image) or (
            not self.cover_staged
            and self.game is not None
            and cover.exists(self.game.game_id)
        )


def add():
    """Add a new game."""
    window = active_window()
    if window.navigation_view.props.visible_page_tag != "details":
        window.navigation_view.push_by_tag("details")
    window.details.add()


def details(game: Game):
    """Show `game`'s details page."""
    window = active_window()
    window.details.game = game
    window.navigation_view.push_by_tag("details")


def edit(game: Game):
    """Edit `game`."""
    details(game)
    active_window().details.edit()


def play(game: Game):
    """Launch `game`, and tell the user if it does not start."""
    process = game.play()

    # `play()` has just stamped `last_played`, which the default sort mode
    # orders by.
    sorter.changed(Gtk.SorterChange.DIFFERENT)

    if SETTINGS.get_boolean("exit-after-launch"):
        # No window left to report a failed launch into, which is the trade the
        # setting makes: the point of it is to be gone by then.
        if app := Gio.Application.get_default():
            app.quit()
        return

    GLib.timeout_add(_LAUNCH_CHECK_DELAY, _check_launch, game, process)


def _check_launch(game: Game, process: "subprocess.Popen[bytes]") -> bool:
    # A command that does not exist fails inside the shell, which exits 127 a
    # moment later; `Popen` reports nothing, so without this the user clicks
    # Play and sees no response at all.
    if (status := process.poll()) not in (None, 0):
        _logger.warning("%s exited %s immediately", game.game_id, status)
        # There may be no window: the game could have been launched from the
        # command line, with nothing presented.
        if window := active_window():
            window.send_toast(_("Couldn't launch {}").format(game.name))

    return GLib.SOURCE_REMOVE


def hide(game: Game):
    """Hide `game` and notify the user with a toast."""
    _set(game, "hidden", value=True)
    active_window().send_toast(
        _("{} hidden").format(game.name),
        undo=lambda: _set(game, "hidden", value=False),
    )


def unhide(game: Game):
    """Unhide `game` and notify the user with a toast."""
    _set(game, "hidden", value=False)
    active_window().send_toast(
        _("{} unhidden").format(game.name),
        undo=lambda: _set(game, "hidden", value=True),
    )


def remove(game: Game):
    """Remove `game` and notify the user with a toast."""
    # The file is kept, marked removed, rather than unlinked: for a manually
    # added game it is the only record that its id is taken.
    _set(game, "removed", value=True)
    active_window().send_toast(
        _("{} removed").format(game.name),
        undo=lambda: _set(game, "removed", value=False),
    )


def remove_all() -> list[Game]:
    """Remove every game that is not already removed, and say which.

    The caller sends the toast rather than this, which is the one place that
    convention is broken: the only thing that asks for this is a dialog
    sitting over the window, and a toast behind that one is a toast nobody
    sees.

    Every game, not the filtered view -- a hidden game the user cannot
    currently see is still one of theirs, and leaving it behind would make
    "all" a lie.
    """
    gone = [game for source in sources.model for game in source if not game.removed]

    for game in gone:
        _set(game, "removed", value=True)

    return gone


def restore(gone: list[Game]):
    """Put back the games a removal took away."""
    for game in gone:
        _set(game, "removed", value=False)


def refresh(*, quiet: bool = False):
    """Scan every source again, and say what changed.

    `quiet` keeps a refresh nobody asked for silent when it found nothing,
    which is the only way the automatic one can run every time the window is
    focused without becoming a toast the user learns to ignore.
    """
    appeared, gone = sources.refresh()

    if quiet and not appeared and not gone:
        return

    # The only thing a scan does that the user cannot undo by hand, so it is
    # the only thing offered back. v2.x put the same button on the same toast.
    active_window().send_toast(
        _refresh_summary(appeared, len(gone)),
        undo=(lambda: restore(gone)) if gone else None,
    )


def _refresh_summary(appeared: int, missing: int) -> str:
    if appeared and missing:
        return _("{} added, {} removed").format(appeared, missing)

    if appeared:
        return ngettext("{} game added", "{} games added", appeared).format(appeared)

    if missing:
        return ngettext("{} game removed", "{} games removed", missing).format(missing)

    return _("No new games found")


def _apply_cover(game: Game, image: "Image.Image | None"):
    try:
        if image:
            cover.save(game.game_id, image)
        else:
            cover.remove(game.game_id)
    except OSError:
        _logger.exception("Could not store the cover for %s", game.game_id)
        active_window().send_toast(_("Couldn't store the cover"))
        return

    # Read back from disk rather than kept from the staged image, so what the
    # user sees from here on is the same file the next scan will find. Removing
    # one leaves a scanned game without artwork until its source is read again
    # -- the launcher's own cover is not ours to reconstruct.
    game.cover = cover.for_game(game.game_id) if image else None


def _set(game: Game, prop: str, *, value: bool):
    # Undoing has to save too, or the toast walks the change back on screen and
    # the next launch brings it straight back.
    game.set_property(prop, value)
    game.save()


def _sort(game1: Game, game2: Game) -> int:
    prop, invert = _SORT_MODES[STATE_SETTINGS.get_string("sort-mode")]
    a = (game2 if invert else game1).get_property(prop)
    b = (game1 if invert else game2).get_property(prop)

    return (
        _name_cmp(a, b)
        if isinstance(a, str)
        else ((a > b) - (a < b)) or _name_cmp(game1.name, game2.name)
    )


def _name_cmp(a: str, b: str) -> int:
    a, b = (name.lower().removeprefix("the ") for name in (a, b))
    return locale.strcoll(a, b)


filter_ = Gtk.EveryFilter()
filter_.append(
    Gtk.BoolFilter(
        expression=Gtk.PropertyExpression.new(Game, None, "removed"),
        invert=True,
    )
)
filter_.append(
    Gtk.BoolFilter(
        expression=Gtk.PropertyExpression.new(Game, None, "blacklisted"),
        invert=True,
    )
)

sorter = Gtk.CustomSorter.new(lambda game1, game2, _: _sort(game1, game2))
STATE_SETTINGS.connect(
    "changed::sort-mode", lambda *_: sorter.changed(Gtk.SorterChange.DIFFERENT)
)

model = Gtk.SortListModel(
    model=Gtk.FilterListModel(
        model=Gtk.FlattenListModel(model=sources.model),
        filter=filter_,
        watch_items=True,
    ),
    sorter=sorter,
)
