# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2022-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel

import math
import sys
import time
from collections.abc import Callable
from gettext import gettext as _
from typing import Any, cast

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from cartridges import SETTINGS, STATE_SETTINGS, cover, errors
from cartridges.collections import Collection
from cartridges.config import PREFIX, PROFILE
from cartridges.errors import FriendlyError
from cartridges.gamepads import GamepadNavigable
from cartridges.games import Game

from . import closures, collections, games, sources
from .collections import CollectionActions, CollectionSidebarItem
from .game_details import GameDetails
from .game_item import GameItem
from .games import GameActions
from .sources import SourceSidebarItem

if sys.platform.startswith("linux"):
    from cartridges import gamepads
    from cartridges.gamepads import Gamepad

GObject.type_ensure(GObject.SignalGroup)

# How long an automatic refresh waits before it is willing to run again.
# Every alt-tab back to the window is a candidate, and re-reading every
# launcher on disk for each of them would be a poor trade for a game that was
# not installed in the last half minute either.
_REFRESH_INTERVAL = 30

type _UndoFunc = Callable[[], Any]


@Gtk.Template(resource_path=f"{PREFIX}/window.ui")
@closures.add(closures.format_, closures.if_, closures.shortcut)
class Window(Adw.ApplicationWindow, GamepadNavigable):
    """The main window."""

    __gtype_name__ = __qualname__

    split_view: Adw.OverlaySplitView = Gtk.Template.Child()
    sidebar: Adw.Sidebar = Gtk.Template.Child()
    sources: Adw.SidebarSection = Gtk.Template.Child()
    collections: Adw.SidebarSection = Gtk.Template.Child()
    new_collection_item: Adw.SidebarItem = Gtk.Template.Child()
    navigation_view: Adw.NavigationView = Gtk.Template.Child()
    header_bar: Adw.HeaderBar = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    progress_bar: Gtk.ProgressBar = Gtk.Template.Child()
    toast_overlay: Adw.ToastOverlay = Gtk.Template.Child()
    view_stack: Adw.ViewStack = Gtk.Template.Child()
    grid: Gtk.GridView = Gtk.Template.Child()
    details: GameDetails = Gtk.Template.Child()

    game_actions: GameActions = Gtk.Template.Child()
    menu_collection_actions: CollectionActions = Gtk.Template.Child()
    collection_signals: GObject.SignalGroup = Gtk.Template.Child()
    model_signals: GObject.SignalGroup = Gtk.Template.Child()
    collections_model: Gtk.FlattenListModel = Gtk.Template.Child()
    collection_models: Gio.ListStore = Gtk.Template.Child()

    menu_collection = GObject.Property(type=Collection)
    collection = GObject.Property(type=Collection)
    model = GObject.Property(type=Gio.ListModel)

    search_text = GObject.Property(type=str)
    show_hidden = GObject.Property(type=bool, default=False)

    settings = GObject.Property(type=Gtk.Settings)

    _selected_sidebar_item = 0

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        if PROFILE == "development":
            self.add_css_class("devel")

        self.settings = self.get_settings()

        flags = Gio.SettingsBindFlags.DEFAULT
        STATE_SETTINGS.bind("width", self, "default-width", flags)
        STATE_SETTINGS.bind("height", self, "default-height", flags)
        STATE_SETTINGS.bind("is-maximized", self, "maximized", flags)
        STATE_SETTINGS.bind("show-sidebar", self.split_view, "show-sidebar", flags)

        self.sources.bind_model(sources.model, SourceSidebarItem)
        self.collection_models.insert(0, collections.model)
        self.collections.bind_model(
            self.collections_model,
            lambda item: (
                CollectionSidebarItem(item) if isinstance(item, Collection) else item
            ),
        )

        self.add_action(STATE_SETTINGS.create_action("show-sidebar"))
        self.add_action(STATE_SETTINGS.create_action("sort-mode"))
        self.add_action(
            Gio.PropertyAction(
                name="show-hidden",
                object=self,
                property_name="show-hidden",
            )
        )
        self.add_action_entries((
            ("search", lambda *_: self.search_entry.grab_focus()),
            ("undo", lambda *_: self._undo()),
            ("refresh", lambda *_: self._schedule_refresh(quiet=False)),
        ))

        # `sources.load()` runs once, in `do_startup`, so a game installed
        # while the window is open would otherwise never turn up. Coming back
        # to the window is when the user is most likely to have just installed
        # one.
        self._refreshed = time.monotonic()
        self._refresh_source = 0
        self.connect("notify::is-active", lambda *_: self._auto_refresh())
        self.connect("destroy", lambda *_: self._cancel_refresh())

        self.insert_action_group("game", self.game_actions)
        self.insert_action_group("collection", self.menu_collection_actions)
        self.collection_signals.connect_closure(
            "notify::removed",
            lambda *_: self._collection_removed(),
            after=False,
        )
        self.model_signals.connect_closure(
            "items-changed",
            lambda model, *_: None if model else self._model_emptied(),
            after=False,
        )
        self.model = games.model

        self._history: dict[Adw.Toast, _UndoFunc] = {}
        self._errors: list[FriendlyError] = []

        # Startup's errors are drained into here by `do_activate`; everything
        # later -- a refresh the user asked for, a cover fetch coming back a
        # minute in -- arrives through this instead, and without it would be
        # queued for a drain that has already happened.
        errors.listen(self.send_error)
        self.connect("destroy", lambda *_: errors.unlisten(self.send_error))

        # Covers are fetched from the scan, which has no window, so the count
        # lives in `cover.py` and the bar follows it. Bound here rather than in
        # the Blueprint because `cover.downloads` is a module-level object and
        # a template has no name for one -- and because a plain property
        # binding with SYNC_CREATE is live immediately, which a `bind`
        # expression would not be.
        for source, target in (("active", "visible"), ("fraction", "fraction")):
            cover.downloads.bind_property(
                source, self.progress_bar, target, GObject.BindingFlags.SYNC_CREATE
            )

    def move_focus(self, direction: Gtk.DirectionType):
        """Move focus in main page."""
        if self.move_popover_focus(direction):
            return

        # Override GTK's child focus by going up to the search bar,
        # instead of doing nothing when going up on the first row of games.
        if direction == Gtk.DirectionType.UP and (game := self._get_focused_game()):
            current_grid_columns = math.floor(self.grid.get_width() / game.get_width())

            if (self._get_current_game_position() - current_grid_columns) < 0:
                self.search_entry.grab_focus()
                return

        # Override GTK's child focus going to the + button, by going to
        # the grid when leaving sidebar instead
        sidebar_direction = (
            Gtk.DirectionType.LEFT
            if Gtk.Widget.get_default_direction() == Gtk.TextDirection.RTL
            else Gtk.DirectionType.RIGHT
        )
        if direction == sidebar_direction and self.sidebar.get_focus_child():
            self.grid.grab_focus()
            return

        if self.child_focus(direction):
            self.props.focus_visible = True
            return

        self.keynav_failed(direction)

    def activate_button_pressed(self):
        """Activate currently focused widget in the main page."""
        if not (focus_widget := self.props.focus_widget):
            return

        focus_widget.activate()

    def return_button_pressed(self):
        """Return to last used widget in main page."""
        if self.can_close_popover():
            return

        grid_visible = self.view_stack.props.visible_child_name == "grid"
        if self.header_bar.get_focus_child():
            focus_widget = self.grid if grid_visible else self.sidebar

        # If the grid is not visible (i.e.  no search results or imports)
        # the search bar is focused as a fallback.
        focus_widget = (
            self.search_entry
            if not grid_visible
            else (self.grid if self.sidebar.get_focus_child() else self.sidebar)
        )

        focus_widget.grab_focus()
        self.props.focus_visible = True

    def search_button_pressed(self):
        """Focus search entry."""
        self.search_entry.grab_focus()

    def options_button_pressed(self):
        """Open the options menu of the focused game, or close it again."""
        if self.can_close_popover():
            return

        if (game_widget := self._get_focused_game()) and isinstance(
            item := game_widget.get_first_child(), GameItem
        ):
            item.toggle_options()
            self.props.focus_visible = True

    def move_popover_focus(self, direction: Gtk.DirectionType) -> bool:
        """If a popover is open, move focus inside it rather than behind it.

        Used by controller navigation. `child_focus()` on the page would walk
        the widgets underneath the popover: the menu stays open while the
        focus leaves it, and from then on nothing the controller does reaches
        the menu at all.
        """
        if not (
            (focus_widget := self.props.focus_widget)
            and (popover := focus_widget.get_ancestor(Gtk.Popover))
        ):
            return False

        # Whether or not it moved. At an edge the answer is to stay put, not to
        # fall through to the page: a menu handles its own wrapping, and
        # anything else has nowhere further to go.
        if popover.child_focus(direction):
            self.props.focus_visible = True

        return True

    def can_close_popover(self) -> bool:
        """If a pop-over menu is open, attempt to close it.

        Used by controller navigation to exit popovers.
        """
        if (focus_widget := self.props.focus_widget) and (
            popover_menu := focus_widget.get_ancestor(Gtk.PopoverMenu)
        ):
            popover_menu.popdown()
            return True
        return False

    def _auto_refresh(self):
        now = time.monotonic()

        if (
            not self.props.is_active
            or not SETTINGS.get_boolean("auto-import")
            or now - self._refreshed < _REFRESH_INTERVAL
        ):
            return

        self._refreshed = now
        self._schedule_refresh(quiet=True)

    def _schedule_refresh(self, *, quiet: bool):
        # Both ways in arrive from inside a GTK dispatch: the menu item and
        # Ctrl+R from a gesture, `auto-import` from the `notify::is-active`
        # GTK emits while it is still delivering a focus change. A scan
        # reaches the whole model chain -- every property it merges onto a
        # `Game` notifies through the flatten, the `watch-items` filter and
        # the sort model, down to the grid -- and re-entering that from
        # inside an emission does not raise. It segfaults inside GTK, with
        # no Python frame to name and nothing in the log. So the scan waits
        # for idle, which is after GTK has laid out and drawn.
        #
        # Dropped rather than queued when one is already waiting: the second
        # scan would find whatever the first had just found, and report
        # nothing over its toast.
        if not self._refresh_source:
            self._refresh_source = GLib.idle_add(self._refresh_now, quiet)

    def _refresh_now(self, quiet: bool) -> bool:
        self._refresh_source = 0
        games.refresh(quiet=quiet)

        return GLib.SOURCE_REMOVE

    def _cancel_refresh(self):
        # A scan waiting on idle outlives the window it would report into.
        if self._refresh_source:
            GLib.source_remove(self._refresh_source)
            self._refresh_source = 0

    def send_toast(self, title: str, *, undo: _UndoFunc | None = None):
        """Notify the user with a toast.

        Optionally display a button allowing the user to `undo` an operation.
        """
        toast = Adw.Toast(title=title, use_markup=False)
        if undo:
            toast.props.button_label = _("Undo")
            toast.props.priority = Adw.ToastPriority.HIGH
            toast.connect("button-clicked", self._undo)
            # Without this the entry outlives the toast, and Ctrl+Z would walk
            # back an operation the user stopped being offered a button for
            # minutes ago -- while the dict grew for the life of the window.
            toast.connect("dismissed", self._forget)
            self._history[toast] = undo

        self.toast_overlay.add_toast(toast)

    def send_error(self, error: FriendlyError):
        """Show `error` to the user, behind any error already showing.

        Several sources can fail in the same startup, and stacking their dialogs
        on top of each other would hide all but the last.
        """
        self._errors.append(error)
        if len(self._errors) == 1:
            self._present_error()

    def _present_error(self):
        error = self._errors[0]
        dialog = Adw.AlertDialog(heading=error.title, body=error.subtitle)
        dialog.add_response("close", _("Close"))
        dialog.connect("closed", lambda *_: self._error_dismissed())
        dialog.present(self)

    def _error_dismissed(self):
        self._errors.pop(0)
        if self._errors:
            self._present_error()

    def _get_focused_game(self) -> Gtk.Widget | None:
        if (focused_game := self.props.focus_widget) and focused_game.get_ancestor(
            Gtk.GridView
        ):
            return focused_game
        return None

    def _get_current_game_position(self) -> int:
        if (game_widget := self._get_focused_game()) and isinstance(
            item := game_widget.get_first_child(), GameItem
        ):
            return item.position
        return 0

    def _collection_removed(self):
        self.collection = None
        self.sidebar.props.selected = 0

    def _model_emptied(self):
        self.model = games.model
        self.sidebar.props.selected = 0

    @Gtk.Template.Callback()
    @staticmethod
    def _show_sidebar_title(_this, layout: str) -> bool:
        right_window_controls = layout.replace("appmenu", "").startswith(":")
        return right_window_controls and not sys.platform.startswith("darwin")

    @Gtk.Template.Callback()
    def _navigate(self, sidebar: Adw.Sidebar, index: int):
        item = sidebar.get_item(index)

        match item:
            case self.new_collection_item:
                collections.add()
                sidebar.props.selected = self._selected_sidebar_item
            case SourceSidebarItem():
                self.collection = None
                self.model = item.model
            case CollectionSidebarItem():
                self.collection = item.collection
                self.model = games.model
            case _:
                self.collection = None
                self.model = games.model

        if item is not self.new_collection_item:
            self._selected_sidebar_item = index

        if self.split_view.props.collapsed:
            self.split_view.props.show_sidebar = False

    @Gtk.Template.Callback()
    def _update_selection(self, sidebar: Adw.Sidebar, *_args):
        if sidebar.props.selected_item is self.new_collection_item:
            sidebar.props.selected = self._selected_sidebar_item
        self._selected_sidebar_item = sidebar.props.selected

    @Gtk.Template.Callback()
    def _setup_sidebar_menu(self, _sidebar, item: Adw.SidebarItem):
        if isinstance(item, CollectionSidebarItem):
            self.menu_collection = item.collection

    @Gtk.Template.Callback()
    def _setup_gamepad_monitor(self, *_args):
        if sys.platform.startswith("linux"):
            Gamepad.window = self  # pyright: ignore[reportPossiblyUnboundVariable]
            gamepads.setup_monitor()  # pyright: ignore[reportPossiblyUnboundVariable]

    @Gtk.Template.Callback()
    def _activate_game(self, grid: Gtk.GridView, position: int):
        model = cast(Gio.ListModel[Game], grid.props.model)

        if (game := model.get_item(position)) is None:
            return

        # Which of the two things clicking the cover does; the button in the
        # overlay does the other. v2.x offered the same swap under the same
        # name, and `GameItem` relabels its button to match.
        if SETTINGS.get_boolean("cover-launches-game"):
            games.play(game)
            return

        games.details(game)

    @Gtk.Template.Callback()
    def _search_started(self, entry: Gtk.SearchEntry):
        entry.grab_focus()

    @Gtk.Template.Callback()
    def _search_changed(self, entry: Gtk.SearchEntry):
        self.search_text = entry.props.text
        entry.grab_focus()

    @Gtk.Template.Callback()
    def _search_activate(self, _entry):
        self.grid.activate_action("list.activate-item", GLib.Variant("u", 0))

    @Gtk.Template.Callback()
    def _stop_search(self, entry: Gtk.SearchEntry):
        entry.props.text = ""
        self.grid.grab_focus()

    def _forget(self, toast: Adw.Toast):
        # `button-clicked` has already popped it when undo is what dismissed it.
        self._history.pop(toast, None)

    def _undo(self, toast: Adw.Toast | None = None):
        if toast:
            # `pop` with a default, not `[]`: whether libadwaita dismisses a
            # toast before or after its button handler is not ours to depend on.
            if undo := self._history.pop(toast, None):
                undo()
            return

        try:
            toast, undo = self._history.popitem()
        except KeyError:
            return

        toast.dismiss()
        undo()
