# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

from gettext import gettext as _
from pathlib import Path
from typing import Any, cast

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from cartridges import SETTINGS, sources
from cartridges.config import PREFIX
from cartridges.sources import Source

from . import sources as ui_sources

_BIDIRECTIONAL = GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL


@Gtk.Template(resource_path=f"{PREFIX}/preferences.ui")
class Preferences(Adw.PreferencesDialog):
    """The application's settings."""

    __gtype_name__ = __qualname__

    exit_after_launch_row: Adw.SwitchRow = Gtk.Template.Child()
    auto_import_row: Adw.SwitchRow = Gtk.Template.Child()
    remove_missing_row: Adw.SwitchRow = Gtk.Template.Child()
    sources_group: Adw.PreferencesGroup = Gtk.Template.Child()

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        for key, row in (
            ("exit-after-launch", self.exit_after_launch_row),
            ("auto-import", self.auto_import_row),
            ("remove-missing", self.remove_missing_row),
        ):
            SETTINGS.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)

        # One row per discovered source and nothing else to keep in step: a
        # module dropped into `cartridges/sources/` gets its row from this,
        # which is the whole reason the settings are keyed by source id rather
        # than declared one key at a time the way v2.x did.
        self.sources_group.bind_model(ui_sources.model, _row)


def _row(item: GObject.Object) -> Gtk.Widget:
    source = cast(Source, item)

    # A source that reads from everywhere at once has nowhere to be pointed, so
    # it gets a plain switch rather than somewhere to put a path.
    if not source.locations:
        row = Adw.SwitchRow(title=source.name)
        source.bind_property("enabled", row, "active", _BIDIRECTIONAL)
        return row

    return _LocatedSourceRow(source)


class _LocatedSourceRow(Adw.ExpanderRow):
    """A source the user can point somewhere other than where it was found."""

    __gtype_name__ = __qualname__

    def __init__(self, source: Source):
        super().__init__(title=source.name, show_enable_switch=True)

        self._source = source
        source.bind_property("enabled", self, "enable-expansion", _BIDIRECTIONAL)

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

        self._location = Adw.ActionRow(title=_("Location"), subtitle_lines=1)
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
