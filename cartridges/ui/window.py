# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2022-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

import math
import sys
import time
from collections.abc import Callable
from gettext import gettext as _
from typing import Any, cast

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from cartridges import SETTINGS, STATE_SETTINGS, cover, errors, gamepads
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

GObject.type_ensure(GObject.SignalGroup)

# How long an automatic refresh waits before it is willing to run again.
# Every alt-tab back to the window is a candidate, and re-reading every
# launcher on disk for each of them would be a poor trade for a game that was
# not installed in the last half minute either.
_REFRESH_INTERVAL = 30

type _UndoFunc = Callable[[], Any]

# The buttons a prompt names, by what an Xbox controller prints on them, and
# what pressing one does.
type _Prompt = tuple[tuple[str, ...], str]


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
    main_menu_button: Gtk.MenuButton = Gtk.Template.Child()
    sort_button: Gtk.MenuButton = Gtk.Template.Child()
    prompts: Adw.WrapBox = Gtk.Template.Child()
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

    # Whether a controller is what the window was last worked with. Set by
    # `Gamepad` on every press it acts on, and cleared here by a key or the
    # pointer, so the prompts come and go with the thing they are about.
    gamepad_active = GObject.Property(type=bool, default=False)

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
            ("game-options", lambda *_: self._toggle_game_options()),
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

        # In the capture phase, so that a key an entry consumes still counts.
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda *_: self._gamepad_idle())
        self.add_controller(keys)

        pointer = Gtk.EventControllerMotion(
            propagation_phase=Gtk.PropagationPhase.CAPTURE
        )
        pointer.connect("motion", lambda *_: self._gamepad_idle())
        self.add_controller(pointer)

        # What the buttons do depends on where the focus is, and every change
        # of context a controller can make moves it: into a menu, into a
        # dialog, onto another page.
        # Set only by a controller's own button for a menu, so that a menu
        # reached by moving to its button and activating it closes as GTK
        # would have it: back on that button.
        self._menu_return: Gtk.Widget | None = None
        for button in self.main_menu_button, self.sort_button:
            button.connect(
                "notify::active", lambda button, _: self._header_menu_toggled(button)
            )

        self._prompts: tuple[_Prompt, ...] = ()
        for signal in "notify::gamepad-active", "notify::focus-widget":
            self.connect(signal, lambda *_: self._update_prompts())

    def move_focus(self, direction: Gtk.DirectionType):
        """Move focus in main page."""
        if self.move_popover_focus(direction):
            return

        # The dialog and nothing behind it: every rule below is about the
        # page, and would send the focus there from under an open dialog.
        if dialog := self.props.visible_dialog:
            self._move_dialog_focus(dialog, direction)
            return

        # Nowhere to move from: closing a dialog or emptying the grid can
        # leave the focus on nothing, and then no direction leads anywhere.
        if not self.props.focus_widget:
            self._focus_content()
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
        if focus_widget := self.props.focus_widget:
            gamepads.activate(focus_widget)

    def return_button_pressed(self):
        """Return to last used widget in main page."""
        if self.can_close_popover():
            return

        if dialog := self.props.visible_dialog:
            # One page back first, where the dialog has pages of its own.
            if not (isinstance(dialog, Adw.PreferencesDialog) and dialog.pop_subpage()):
                dialog.close()
            return

        # From the grid to the sidebar, and from anywhere else -- the sidebar,
        # the search entry, a button in the header bar -- back to the grid.
        # If the grid is not visible (i.e.  no search results or imports)
        # the search bar is focused as a fallback.
        grid_visible = self.view_stack.props.visible_child_name == "grid"
        focus_widget = (
            self.search_entry
            if not grid_visible
            else (self.sidebar if self._get_focused_game() else self.grid)
        )

        focus_widget.grab_focus()
        self.props.focus_visible = True

    def filter_button_pressed(self):
        """Open the Sort & Filter menu, or close it again."""
        self._toggle_header_menu(self.sort_button)

    def secondary_button_pressed(self):
        """Do what the cover of the focused game does not.

        The button on the cover, for input that cannot hover to reveal it:
        whichever of playing the game and showing its details the activate
        button is not doing.
        """
        if self._busy() or not (item := self._get_focused_item()) or not item.game:
            return

        if SETTINGS.get_boolean("cover-launches-game"):
            games.details(item.game)
        else:
            games.play(item.game)

    def options_button_pressed(self):
        """Open the options menu of the focused game, or close it again."""
        self._toggle_game_options()

    def menu_button_pressed(self):
        """Open the main menu, or close it again."""
        self._toggle_header_menu(self.main_menu_button)

    def _toggle_header_menu(self, button: Gtk.MenuButton):
        if self.can_close_popover() or self.props.visible_dialog:
            return

        # Where to put the focus back. A menu a button opened from the grid
        # should leave the grid as it found it; left alone, GTK hands the
        # focus to the menu's own button, up in the header bar, and the next
        # direction starts from there.
        self._menu_return = self.props.focus_widget
        gamepads.toggle_menu(button)
        self.props.focus_visible = True

    def _header_menu_toggled(self, button: Gtk.MenuButton):
        if button.props.active or not (target := self._menu_return):
            return

        # Once GTK has finished closing it: the popover gives the focus to
        # its button on the way out, after this, and would undo it.
        self._menu_return = None
        GLib.idle_add(self._return_menu_focus, button, target)

    def _return_menu_focus(self, button: Gtk.MenuButton, target: Gtk.Widget) -> bool:
        # Not when the focus has gone somewhere of its own accord: an entry
        # in the menu can open a dialog or another page.
        focus_widget = self.props.focus_widget
        if not focus_widget or focus_widget.is_ancestor(button):
            if target.get_mapped():
                target.grab_focus()
            else:
                self._focus_content()

        return GLib.SOURCE_REMOVE

    def switch_button_pressed(self, step: int):
        """Show the previous or the next source or collection in the sidebar."""
        if self._busy():
            return

        count = cast(Gio.ListModel, self.sidebar.props.items).get_n_items()
        index = self.sidebar.props.selected

        for _item in range(count):
            index = (index + step) % count
            item = self.sidebar.get_item(index)

            # "New Collection" is in the sidebar's model but is a button, not
            # somewhere to be.
            if (
                item
                and item is not self.new_collection_item
                and item.props.visible
                and item.props.enabled
            ):
                break
        else:
            return

        self.sidebar.props.selected = index
        self._navigate(self.sidebar, index)
        self._focus_content()

    def _gamepad_idle(self) -> bool:
        self.gamepad_active = False

        # Seen, not handled: the key still goes wherever it was going.
        return False

    def _update_prompts(self):
        if not self.gamepad_active or (prompts := self._get_prompts()) == self._prompts:
            return

        self._prompts = prompts
        self.prompts.remove_all()

        for buttons, action in prompts:
            prompt = Gtk.Box(spacing=6)

            for button in buttons:
                label = Gtk.Label(label=button)
                label.add_css_class("pad-button")
                prompt.append(label)

            label = Gtk.Label(label=action)
            label.add_css_class("dimmed")
            prompt.append(label)

            self.prompts.append(prompt)

    def _get_prompts(self) -> tuple[_Prompt, ...]:
        select = (("A",), _("Select"))

        if self._busy():
            return (select, (("B",), _("Close")))

        if self.navigation_view.props.visible_page is self.details:
            back = _("Cancel") if self.details.editing else _("Back")
            return (select, (("B",), back))

        common = (
            (("Y",), _("Sort & Filter")),
            (("LB", "RB"), _("Switch")),
            (("Select",), _("Main Menu")),
        )

        if not self._get_focused_item():
            return (select, (("B",), _("Back")), *common)

        # The same swap `_activate_game` and `secondary_button_pressed` make.
        cover, other = _("Details"), _("Play")
        if SETTINGS.get_boolean("cover-launches-game"):
            cover, other = other, cover

        return (
            (("A",), cover),
            (("X",), other),
            (("Start",), _("Options")),
            *common,
        )

    def _busy(self) -> bool:
        # Something is open over the page, and has the buttons until it closes.
        focus_widget = self.props.focus_widget
        return bool(
            self.props.visible_dialog
            or (focus_widget and focus_widget.get_ancestor(Gtk.Popover))
        )

    def _focus_content(self):
        grid_visible = self.view_stack.props.visible_child_name == "grid"
        (self.grid if grid_visible else self.search_entry).grab_focus()
        self.props.focus_visible = True

    def _toggle_game_options(self):
        if self.can_close_popover() or self.props.visible_dialog:
            return

        if item := self._get_focused_item():
            item.toggle_options()
            self.props.focus_visible = True

    def _move_dialog_focus(self, dialog: Adw.Dialog, direction: Gtk.DirectionType):
        # Into it first, should the focus have been left behind it.
        focus_widget = self.props.focus_widget
        inside = focus_widget and focus_widget.is_ancestor(dialog)

        if dialog.child_focus(direction if inside else Gtk.DirectionType.TAB_FORWARD):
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
        """If a popover is open, attempt to close it.

        Used by controller navigation to exit popovers. Any popover, not only
        a menu: the list a combo row drops down is one too.
        """
        if (focus_widget := self.props.focus_widget) and (
            popover := focus_widget.get_ancestor(Gtk.Popover)
        ):
            popover.popdown()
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
        # the sort model, down to the grid. So the scan waits for idle, which
        # is after GTK has finished what it was in the middle of, and laid
        # out and drawn.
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

    def _get_focused_item(self) -> GameItem | None:
        if (game_widget := self._get_focused_game()) and isinstance(
            item := game_widget.get_first_child(), GameItem
        ):
            return item
        return None

    def _get_current_game_position(self) -> int:
        return item.position if (item := self._get_focused_item()) else 0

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
        gamepads.Gamepad.window = self
        gamepads.setup_monitor()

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
