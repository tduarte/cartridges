# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2022-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
# SPDX-FileCopyrightText: Copyright 2026 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte


import sys
from datetime import UTC, datetime
from gettext import gettext as _
from typing import Any, cast
from urllib.parse import quote

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from cartridges import cover
from cartridges.config import PREFIX
from cartridges.gamepads import GamepadNavigable
from cartridges.games import EDITABLE, Game

from . import active_window, closures
from .collections import CollectionActions, CollectionsBox
from .cover import Cover  # noqa: F401
from .games import GameActions, GameEditable

# What a file chooser offers by default. PIL and GDK between them read more
# than this, so "All Files" stays available -- an image the list does not name
# still works, and anything else is caught when it fails to open.
_IMAGE_TYPES = (
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/svg+xml",
    "image/tiff",
    "image/webp",
)


@Gtk.Template(resource_path=f"{PREFIX}/game-details.ui")
@closures.add(closures.bool_, closures.format_, closures.if_)
class GameDetails(Adw.NavigationPage, GamepadNavigable):
    """The details of a game."""

    __gtype_name__ = __qualname__

    collections_box: CollectionsBox = Gtk.Template.Child()
    name_entry: Adw.EntryRow = Gtk.Template.Child()
    developer_entry: Adw.EntryRow = Gtk.Template.Child()
    executable_entry: Adw.EntryRow = Gtk.Template.Child()
    name_restore: Gtk.Button = Gtk.Template.Child()
    developer_restore: Gtk.Button = Gtk.Template.Child()
    executable_restore: Gtk.Button = Gtk.Template.Child()
    cover_overlay: Gtk.Overlay = Gtk.Template.Child()

    game_actions: GameActions = Gtk.Template.Child()
    collection_actions: CollectionActions = Gtk.Template.Child()
    game_editable: GameEditable = Gtk.Template.Child()
    game_signals: GObject.SignalGroup = Gtk.Template.Child()

    game = GObject.Property(type=Game)
    editing = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        group = Gio.SimpleActionGroup()
        group.add_action_entries((
            ("edit", lambda *_: self.edit()),
            ("cancel", lambda *_: self._cancel()),
            ("apply", lambda *_: self._apply()),
            ("set-cover", lambda *_: self._choose_cover()),
            ("remove-cover", lambda *_: self.game_editable.stage_cover_removal()),
            (
                "search-on",
                lambda _action, param, *_: Gio.AppInfo.launch_default_for_uri(
                    param.get_string().format(quote(cast(Game, self.game).name))
                ),
                "s",
            ),
        ))
        self.insert_action_group("details", group)

        for prop, action in ("valid", "apply"), ("removable", "remove-cover"):
            self.game_editable.bind_property(
                prop,
                cast(Gio.SimpleAction, group.lookup_action(action)),
                "enabled",
                GObject.BindingFlags.SYNC_CREATE,
            )

        self.insert_action_group("game", self.game_actions)
        self.insert_action_group("collection", self.collection_actions)

        drop_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop_target.connect("drop", self._drop_cover)
        self.cover_overlay.add_controller(drop_target)

        # Leaving edit mode has to discard a staged cover as surely as entering
        # it does: it is drawn by the same widget the details page uses, so
        # without this a cancelled edit keeps showing a cover that was never
        # stored.
        self.connect("notify::editing", lambda *_: self.game_editable.reset())

        # Driven from here rather than bound in Blueprint: an expression bind
        # is not evaluated until something it watches notifies, so a button
        # bound that way would sit at its default on open.
        for name in EDITABLE:
            self._entry(name).connect("notify::text", self._update_restore)
            self._restore(name).connect("clicked", self._restore_clicked, name)
        self.connect("notify::game", self._update_restore)
        self.connect("notify::editing", self._update_restore)
        self._update_restore()

        for name in "hidden", "removed":
            self.game_signals.connect_closure(
                f"notify::{name}",
                lambda *_: self.activate_action("navigation.pop"),
                after=False,
            )

    def move_focus(self, direction: Gtk.DirectionType):
        """Move focus in game details page."""
        if active_window().move_popover_focus(direction):
            return

        if self.child_focus(direction):
            active_window().props.focus_visible = True
            return

        self.keynav_failed(direction)

    def activate_button_pressed(self):
        """Activate currently focused widget in the game details page."""
        if not (focus_widget := active_window().props.focus_widget):
            return

        focus_widget.activate()

    def return_button_pressed(self):
        """Cancel the current action in page."""
        if active_window().can_close_popover():
            return

        self._cancel()

    def add(self):
        """Add a new game."""
        self.game = None
        self.edit()

    def edit(self):
        """Enter edit mode."""
        self.editing = True
        self.name_entry.grab_focus()

    def _apply(self):
        self.game_editable.apply()
        self.game = self.game_editable.game
        self.editing = False

    def _entry(self, name: str) -> Adw.EntryRow:
        return getattr(self, f"{name}_entry")

    def _restore(self, name: str) -> Gtk.Button:
        return getattr(self, f"{name}_restore")

    def _update_restore(self, *_args):
        # Shown for a field that differs from what the game's launcher says,
        # whether the user changed it in an earlier session or just now. A
        # manually added game has no launcher, so it never shows one.
        launcher = cast(Game, self.game).launcher if self.game else {}

        for name in EDITABLE:
            differs = self._entry(name).props.text != (launcher.get(name) or "")
            self._restore(name).props.visible = name in launcher and differs

    def _restore_clicked(self, _button: Gtk.Button, name: str):
        # Only the entry: like every other change on this page, it is stored by
        # Apply, which sees the launcher's value and stops counting it an edit.
        if self.game:
            self._entry(name).props.text = cast(Game, self.game).launcher[name] or ""

    def _choose_cover(self):
        images = Gtk.FileFilter(name=_("Images"))
        for mime_type in _IMAGE_TYPES:
            images.add_mime_type(mime_type)

        all_files = Gtk.FileFilter(name=_("All Files"))
        all_files.add_pattern("*")

        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.splice(0, 0, (images, all_files))

        dialog = Gtk.FileDialog(
            title=_("Set Cover"),
            filters=filters,
            default_filter=images,
        )
        dialog.open(active_window(), None, self._open_cover)

    def _open_cover(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult):
        try:
            file = dialog.open_finish(result)
        except GLib.Error as error:
            # Dismissing the chooser is not a failure to report.
            if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                active_window().send_toast(_("Couldn't open the image"))
            return

        if file:
            self._stage_cover(file)

    def _drop_cover(self, _target, files: Gdk.FileList, *_args) -> bool:
        # Only while editing: a drop anywhere else would commit a cover without
        # the Apply the rest of this page is built around.
        if not self.editing or not (dropped := files.get_files()):
            return False

        return self._stage_cover(dropped[0])

    def _stage_cover(self, file: Gio.File) -> bool:
        # A path, not a stream: `cover.convert` falls back to GDK for the
        # formats PIL will not open, and GDK reads those from a file name.
        if not (path := file.get_path()) or not (image := cover.convert(path)):
            active_window().send_toast(_("Couldn't open the image"))
            return False

        self.game_editable.stage_cover(image)
        return True

    @Gtk.Template.Callback()
    def _activate_apply(self, _entry):
        self.activate_action("details.apply")

    @Gtk.Template.Callback()
    def _cancel(self, *_args):
        if not (self.editing and self.game):
            self.activate_action("navigation.pop")
        self.editing = False

    @Gtk.Template.Callback()
    def _setup_collections(self, button: Gtk.MenuButton, *_args):
        if button.props.active:
            self.collections_box.build()
        else:
            self.collections_box.finish()

    @Gtk.Template.Callback()
    @staticmethod
    def _downscale(this: Gtk.Widget, cover: Gdk.Paintable | None) -> Gdk.Texture | None:
        if cover and (renderer := cast(Gtk.Native, this.props.root).get_renderer()):
            cover.snapshot(snapshot := Gtk.Snapshot(), 3, 3)
            if node := snapshot.to_node():
                return renderer.render_texture(node)

        return None

    @Gtk.Template.Callback()
    @staticmethod
    def _relative_date(_this, timestamp: int) -> str:
        date = datetime.fromtimestamp(timestamp, UTC)
        now = datetime.now(UTC)
        return (
            _("Never")
            if not timestamp
            else _("Today")
            if (n_days := (now - date).days) == 0
            else _("Yesterday")
            if n_days == 1
            else date.strftime("%A")
            if n_days <= (day_of_week := now.weekday())
            else _("Last Week")
            if n_days <= day_of_week + 7
            else _("This Month")
            if n_days <= (day_of_month := now.day)
            else _("Last Month")
            if n_days <= day_of_month + 30
            else date.strftime("%B")
            if n_days < (day_of_year := now.timetuple().tm_yday)
            else _("Last Year")
            if n_days <= day_of_year + 365
            else date.strftime("%Y")
        )

    @Gtk.Template.Callback()
    @staticmethod
    def _format_more_info(_this, label: str) -> str:
        executable = _("program")
        filename = _("file.txt")
        path = _("/path/to/{}")
        command = "xdg-open"

        if sys.platform.startswith("darwin"):
            command = "open"
        elif sys.platform.startswith("win32"):
            executable += ".exe"
            path = _(r"C:\path\to\{}")
            command = "start"

        return label.format(
            executable,
            path.format(executable),
            filename,
            command,
            path.format(filename),
        )
