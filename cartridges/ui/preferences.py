# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import shutil
from gettext import gettext as _
from pathlib import Path
from typing import Any, cast

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from cartridges import DATA_DIR, SETTINGS, STATE_SETTINGS, sources
from cartridges.config import PREFIX
from cartridges.sources import Source

from . import games

_BIDIRECTIONAL = GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL

# What the user has to type before Reset will do anything. The app's own name,
# untranslated, so that what the dialog shows and what it accepts cannot drift
# apart in a locale nobody reading this speaks.
_RESET_WORD = "Cartridges"

# Everything this app has ever written. `DATA_DIR` is not keyed by app id --
# the library is deliberately the same one v2.x wrote, and the development
# build reads it too -- so this takes the real library with it either way.
_OURS = (
    DATA_DIR,
    Path(GLib.get_user_config_dir(), "cartridges"),
    Path(GLib.get_user_cache_dir(), "cartridges"),
)


@Gtk.Template(resource_path=f"{PREFIX}/preferences.ui")
class Preferences(Adw.PreferencesDialog):
    """The application's settings."""

    __gtype_name__ = __qualname__

    exit_after_launch_row: Adw.SwitchRow = Gtk.Template.Child()
    cover_launches_game_row: Adw.SwitchRow = Gtk.Template.Child()
    auto_import_row: Adw.SwitchRow = Gtk.Template.Child()
    remove_missing_row: Adw.SwitchRow = Gtk.Template.Child()
    sgdb_key_row: Adw.PasswordEntryRow = Gtk.Template.Child()
    sgdb_row: Adw.SwitchRow = Gtk.Template.Child()
    sgdb_prefer_row: Adw.SwitchRow = Gtk.Template.Child()
    sgdb_animated_row: Adw.SwitchRow = Gtk.Template.Child()
    sources_group: Adw.PreferencesGroup = Gtk.Template.Child()
    reset_row: Adw.ButtonRow = Gtk.Template.Child()

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        for key, row in (
            ("exit-after-launch", self.exit_after_launch_row),
            ("cover-launches-game", self.cover_launches_game_row),
            ("auto-import", self.auto_import_row),
            ("remove-missing", self.remove_missing_row),
            ("sgdb", self.sgdb_row),
            ("sgdb-prefer", self.sgdb_prefer_row),
            ("sgdb-animated", self.sgdb_animated_row),
        ):
            SETTINGS.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)

        # The one setting in here that is a credential. It is masked because
        # `Adw.PasswordEntryRow` masks it, and it goes no further than the
        # GSettings key `cartridges/sgdb.py` reads it back out of.
        SETTINGS.bind(
            "sgdb-key", self.sgdb_key_row, "text", Gio.SettingsBindFlags.DEFAULT
        )

        # A switch with no key behind it reads as on while doing nothing, so
        # the three below follow the key. In Python rather than as a Blueprint
        # expression: a `<binding>` in a template is not evaluated until one of
        # the properties it watches notifies, which would leave the rows live
        # on open and correct only once the user had typed something.
        self.sgdb_key_row.connect("notify::text", self._sgdb_changed)
        self.sgdb_row.connect("notify::active", self._sgdb_changed)
        self._sgdb_changed()

        # One row per discovered source and nothing else to keep in step: a
        # module dropped into `cartridges/sources/` gets its row from this,
        # which is the whole reason the settings are keyed by source id rather
        # than declared one key at a time the way v2.x did.
        self.sources_group.bind_model(_model, _row)

    def _sgdb_changed(self, *_args: object):
        keyed = bool(self.sgdb_key_row.props.text.strip())
        self.sgdb_row.props.sensitive = keyed

        # These two say what to do about artwork the app would otherwise have,
        # so they mean nothing until the lookup itself is switched on.
        for row in (self.sgdb_prefer_row, self.sgdb_animated_row):
            row.props.sensitive = keyed and self.sgdb_row.props.active

    @Gtk.Template.Callback()
    def _remove_all(self, *_args: object):
        # No confirmation, deliberately: this is undoable, and the HIG asks for
        # a dialog in front of destruction the user cannot walk back. The toast
        # goes on this dialog rather than the window, which is behind it.
        if not (gone := games.remove_all()):
            self.add_toast(Adw.Toast(title=_("No games to remove"), use_markup=False))
            return

        toast = Adw.Toast(
            title=_("All games removed"),
            button_label=_("Undo"),
            priority=Adw.ToastPriority.HIGH,
            use_markup=False,
        )
        toast.connect("button-clicked", lambda *_: games.restore(gone))
        self.add_toast(toast)

    @Gtk.Template.Callback()
    def _reset(self, *_args: object):
        self.reset_dialog().choose(self, None, self._reset_chosen)

    def reset_dialog(self) -> Adw.AlertDialog:
        """Build the confirmation that stands in front of `reset()`.

        Handed back rather than presented so that the one thing in this app
        with no undo can be driven by `tests/smoke_window.py` -- which is the
        only gate that can build a widget at all.
        """
        dialog = Adw.AlertDialog(
            heading=_("Reset Cartridges?"),
            body=_(
                "Every game, cover, collection and setting stored by this app "
                "will be deleted, and the app will close. This cannot be undone."
            ),
        )

        entry = Adw.EntryRow(title=_("Type “{}” to confirm").format(_RESET_WORD))
        group = Adw.PreferencesGroup()
        group.add(entry)
        dialog.props.extra_child = group

        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("reset", _("Reset"))
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_enabled("reset", False)
        dialog.props.default_response = "cancel"
        dialog.props.close_response = "cancel"

        entry.connect(
            "changed",
            lambda row: dialog.set_response_enabled(
                "reset", row.props.text.strip() == _RESET_WORD
            ),
        )

        return dialog

    def _reset_chosen(self, dialog: Adw.AlertDialog, result: Gio.AsyncResult):
        if dialog.choose_finish(result) == "reset":
            reset()


def reset():
    """Delete everything this app stores, and close it.

    Not undoable and not meant to be: it exists so a library that has gone
    wrong can be started over without hunting through three XDG directories by
    hand. `_reset` is what makes sure the user meant it.
    """
    for directory in _OURS:
        shutil.rmtree(directory, ignore_errors=True)

    for settings in (SETTINGS, STATE_SETTINGS):
        for key in settings.props.settings_schema.list_keys():
            settings.reset(key)

    # The library is held in memory as well as on disk, and the sources would
    # write it all back out the moment anything touched a game.
    if app := Gio.Application.get_default():
        app.quit()


def _order(left: Source, right: Source, *_args: object) -> int:
    """Sort the sources that expand ahead of the ones that do not."""
    first = (not left.locations, left.name.casefold())
    second = (not right.locations, right.name.casefold())

    return (first > second) - (first < second)


# Alphabetical within each shape, but every expander first. An expander keeps
# its switch inboard to leave room for the chevron, so interleaving the two
# shapes reads as a column of switches that cannot hold a line -- which is why
# v2.x listed its one plain source last as well. `separate-rows` on the group
# does the other half of the work, giving each source its own card so the
# remaining step between the two shapes falls on a card edge.
_model = Gtk.SortListModel(model=sources.model, sorter=Gtk.CustomSorter.new(_order))


def _row(item: GObject.Object) -> Gtk.Widget:
    source = cast(Source, item)

    if source.locations:
        return _LocatedSourceRow(source)

    # A source that reads from everywhere at once has nowhere to be pointed, so
    # it gets a plain switch rather than somewhere to put a path.
    row = Adw.SwitchRow(title=source.name)
    row.add_prefix(Gtk.Image(icon_name=source.icon_name))
    source.bind_property("enabled", row, "active", _BIDIRECTIONAL)

    return row


class _LocatedSourceRow(Adw.ExpanderRow):
    """A source the user can point somewhere other than where it was found."""

    __gtype_name__ = __qualname__

    def __init__(self, source: Source):
        super().__init__(title=source.name, show_enable_switch=True)

        self._source = source
        source.bind_property("enabled", self, "enable-expansion", _BIDIRECTIONAL)
        self.add_prefix(Gtk.Image(icon_name=source.icon_name))

        self._reset = Gtk.Button(
            icon_name="edit-clear-symbolic",
            tooltip_text=_("Reset Location"),
            valign=Gtk.Align.CENTER,
        )
        self._reset.add_css_class("flat")
        self._reset.connect("clicked", self._clear)

        choose = Gtk.Button(
            icon_name="folder-symbolic",
            tooltip_text=_("Choose Location"),
            valign=Gtk.Align.CENTER,
        )
        choose.add_css_class("flat")
        choose.connect("clicked", self._choose)

        # `.property` is what makes the path the thing being read and the
        # label the caption above it, rather than the other way around.
        self._location = Adw.ActionRow(title=_("Location"), subtitle_lines=1)
        self._location.add_css_class("property")
        self._location.add_suffix(self._reset)
        self._location.add_suffix(choose)
        self.add_row(self._location)

        self._refresh()

    def _refresh(self):
        override = sources.location(self._source.id)
        found = next((path for path in self._source.locations if path.is_dir()), None)

        # The override even when it has gone missing: the user set it, and
        # showing them where the source is reading instead would be a lie --
        # `resolve()` deliberately does not fall back.
        self._location.props.subtitle = str(override or found or _("Not installed"))
        self._reset.props.visible = override is not None

    def _choose(self, *_args: object):
        dialog = Gtk.FileDialog(title=_("Select Location"), modal=True)

        if (current := sources.location(self._source.id)) and current.is_dir():
            dialog.props.initial_folder = Gio.File.new_for_path(str(current))

        dialog.select_folder(cast(Gtk.Window, self.get_root()), None, self._chosen)

    def _chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, *_args: object):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            # Dismissing the chooser is not an error; it is the usual way out
            # of one.
            return

        if folder and (path := folder.get_path()):
            sources.set_location(self._source.id, Path(path))
            self._refresh()

    def _clear(self, *_args: object):
        sources.set_location(self._source.id, None)
        self._refresh()
