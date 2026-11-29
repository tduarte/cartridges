# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Present the real `Window` and work it from a controller.

`smoke_window.py` builds the window without presenting it, which is enough for
templates and not enough for this: the grid makes no children until it is
allocated, a popover cannot open over a surface that is not there, and where
the focus goes when a menu or a dialog closes is decided by GTK as it happens.
So this one is presented -- on a compositor of its own, which `tests/smoke.sh`
starts headless so nothing ever appears on the developer's screen.

It has to be a display on which the window is *active*, too, which is more
than most headless ones offer; `tests/display.sh` says why. A controller is
ignored by a window in the background, so on any other display the first
button pressed here does nothing at all.

No controller is involved. `Gamepad.press` is handed the button codes one
would send, which runs everything from the button mapping down.

Run it through `tests/smoke.sh`, which supplies the isolated environment.
"""

import sys
import time
import traceback
from collections.abc import Callable

import gi

# `cartridges/__init__.py` pins these too, but import sorting puts it after
# `gi.repository`, and by then GI has already picked a version and warned.
gi.require_versions({"Gtk": "4.0", "Adw": "1"})

from gi.events import GLibEventLoopPolicy
from gi.repository import Adw, Gio, GLib, Gtk

from cartridges import STATE_SETTINGS, collections
from cartridges.application import Application
from cartridges.collections import Collection
from cartridges.config import APP_ID
from cartridges.gamepads import Gamepad
from cartridges.ui.collection_details import CollectionDetails
from cartridges.ui.collections import CollectionButton
from cartridges.ui.game_item import GameItem
from cartridges.ui.preferences import Preferences
from cartridges.ui.window import Window

# What evdev calls the buttons, as `Gamepad.press` reads them.
ACTIVATE, RETURN, FILTER, SECONDARY = 304, 305, 307, 308
LEFT_SHOULDER, RIGHT_SHOULDER = 310, 311
MENU, OPTIONS = 314, 315
UP, DOWN, RIGHT = 544, 545, 547

# Long enough for a loaded machine, short enough that a step which is never
# going to pass does not look like a hang.
TIMEOUT = 5.0

# What a step is called, what it does -- a button to press, or anything else
# to call -- and whether it has worked.
type _Action = int | Callable[[], object]
type _Step = tuple[str, tuple[_Action, ...], Callable[[], bool]]

_failures: list[str] = []


class _Probe:
    def __init__(self, app: Application):
        self.app = app
        self.window = Window(application=app)
        self.window.present()

        self.pad = Gamepad()
        self.item: GameItem | None = None
        self.before: Gtk.Widget | None = None
        self.selected = 0
        self.sort = ""
        self.switch: Adw.SwitchRow | None = None
        self.was_active = False
        self.group: Gtk.Widget | None = None
        self.other: Gtk.Window | None = None

        # Otherwise the menu has no collection buttons, and closing it from one
        # of them is the case that used to hand the focus to the wrong game.
        collections.model.append(Collection(name="Smoke"))

        self._steps = iter((
            *self._options_menu(),
            *self._other_buttons(),
            *self._dialogs(),
            *self._background(),
        ))
        self._next()

    def _options_menu(self) -> tuple[_Step, ...]:
        return (
            (
                "the window is active and a game in the grid takes the focus",
                (),
                # Asked for again on every poll: the grid has no children to
                # give the focus to until it has been allocated. And active,
                # because a controller is ignored by a window that is not.
                lambda: (
                    self.window.props.is_active
                    and self.window.grid.grab_focus()
                    and bool(self._focused_item())
                ),
            ),
            (
                "the options button opens the menu and the focus goes into it",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
            ),
            (
                "the prompts appear, and say what the buttons do in a menu",
                (),
                lambda: self.window.gamepad_active and "Close" in self._prompts(),
            ),
            (
                "a direction moves through the menu, not the grid behind it",
                (DOWN,),
                lambda: self._in_menu() and self._focus() is not self.before,
            ),
            (
                "the return button closes the menu and the same game has the focus",
                (RETURN,),
                lambda: not self._menu_open() and self._focused_item() is self.item,
            ),
            (
                "the grid can be moved through again afterwards",
                (RIGHT,),
                lambda: self._focused_item() not in {None, self.item},
            ),
            (
                "and the prompts say what the buttons do there instead",
                (),
                lambda: "Options" in self._prompts() and "Close" not in self._prompts(),
            ),
            (
                "the options button opens the menu of the game now focused",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
            ),
            (
                "the options button closes it again",
                (OPTIONS,),
                lambda: not self._menu_open() and self._focused_item() is self.item,
            ),
            (
                "the menu opens again",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
            ),
            (
                "up from the first entry wraps round to the collections",
                (UP,),
                lambda: isinstance(self._focus(), CollectionButton),
            ),
            (
                "closing from a collection button still leaves the same game focused",
                (RETURN,),
                lambda: not self._menu_open() and self._focused_item() is self.item,
            ),
            (
                "the keyboard's menu key opens the same menu",
                (self._game_options,),
                lambda: self._menu_open() and self._in_menu(),
            ),
            (
                "and closes it",
                (self._game_options,),
                lambda: not self._menu_open() and self._focused_item() is self.item,
            ),
        )

    def _other_buttons(self) -> tuple[_Step, ...]:
        return (
            (
                "the secondary button plays the focused game",
                (SECONDARY,),
                lambda: bool(self.item and self.item.game.last_played),
            ),
            (
                "a shoulder button shows the next place in the sidebar",
                (self._remember_place, RIGHT_SHOULDER),
                lambda: (
                    self.window.sidebar.props.selected != self.selected
                    and bool(self._focused_item())
                ),
            ),
            (
                # The collection made above, which has nothing in it.
                "somewhere with no games puts the focus on the search entry",
                (RIGHT_SHOULDER,),
                lambda: (
                    self.window.view_stack.props.visible_child_name != "grid"
                    and self._in_search()
                ),
            ),
            (
                "past the last place it wraps, skipping New Collection",
                (RIGHT_SHOULDER,),
                lambda: (
                    self.window.sidebar.props.selected == self.selected
                    and bool(self._focused_item())
                ),
            ),
            (
                "the other shoulder button goes the other way",
                (LEFT_SHOULDER, LEFT_SHOULDER),
                lambda: (
                    self.window.sidebar.props.selected == self.selected + 1
                    and bool(self._focused_item())
                ),
            ),
            (
                "with the focus nowhere, a direction finds the grid",
                (LEFT_SHOULDER, self._drop_focus, DOWN),
                lambda: bool(self._focused_item()),
            ),
            (
                "the view button opens the main menu and the focus goes into it",
                (MENU,),
                self._in_main_menu,
            ),
            (
                "closing it puts the focus back on the game, not in the header bar",
                (RETURN,),
                lambda: (
                    not self.window.main_menu_button.props.active
                    and self._focused_item() is self.item
                ),
            ),
            (
                "the filter button opens Sort & Filter and the focus goes into it",
                (FILTER,),
                lambda: self._in(self.window.sort_button),
            ),
            (
                "picking an order there sorts, closes it, and returns to the grid",
                (self._remember_sort, DOWN, ACTIVATE),
                lambda: (
                    STATE_SETTINGS.get_string("sort-mode") != self.sort
                    and not self.window.sort_button.props.active
                    and bool(self._focused_item())
                ),
            ),
            (
                "up from the first row is the search entry",
                (UP,),
                self._in_search,
            ),
            (
                "and the return button goes from there to the grid, not the sidebar",
                (RETURN,),
                lambda: bool(self._focused_item()),
            ),
            (
                "the view button opens the main menu again",
                (MENU,),
                self._in_main_menu,
            ),
            (
                "a direction moves through it",
                (DOWN,),
                lambda: self._in_main_menu() and self._focus() is not self.before,
            ),
        )

    def _dialogs(self) -> tuple[_Step, ...]:
        return (
            (
                # Still on "Preferences", the second entry of the main menu.
                "the activate button opens the preferences from the menu",
                (ACTIVATE,),
                lambda: self._in_dialog(Preferences),
            ),
            (
                "a direction moves through the rows of a dialog",
                (self._remember_group, DOWN),
                lambda: (
                    self._in_dialog(Preferences) and self._focus() is not self.before
                ),
            ),
            (
                "the activate button flips the switch it is on",
                (self._remember_switch, ACTIVATE),
                lambda: bool(
                    self.switch and self.switch.props.active is not self.was_active
                ),
            ),
            (
                "moving down gets from one group of rows to the next",
                (DOWN, DOWN),
                lambda: self._group() not in {None, self.group},
            ),
            (
                "the return button closes the dialog",
                (RETURN,),
                lambda: not self.window.props.visible_dialog,
            ),
            (
                "a direction afterwards finds the grid again",
                (DOWN,),
                lambda: bool(self._focused_item()),
            ),
            (
                "a game's menu opens once more",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
            ),
            (
                # Edit, Hide, Remove, New Collection.
                "New Collection in it opens its dialog",
                (DOWN, DOWN, DOWN, ACTIVATE),
                lambda: self._in_dialog(CollectionDetails),
            ),
            (
                "its icons can be reached and picked",
                (DOWN, ACTIVATE),
                lambda: (
                    isinstance(focus := self._focus(), Gtk.ToggleButton)
                    and focus.props.active
                ),
            ),
            (
                "the return button closes it without making a collection",
                (RETURN,),
                lambda: (
                    not self.window.props.visible_dialog
                    and collections.model.props.n_items == 1
                ),
            ),
            (
                "and a direction finds the grid again",
                (DOWN,),
                lambda: bool(self._focused_item()),
            ),
        )

    def _background(self) -> tuple[_Step, ...]:
        return (
            (
                "another window takes the focus",
                (self._open_other,),
                lambda: not self.window.props.is_active,
            ),
            (
                "the controller does nothing while the window is in the background",
                (OPTIONS, self._close_other),
                lambda: self.window.props.is_active and not self._menu_open(),
            ),
            (
                "and works again once it is back",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
            ),
        )

    def _do(self, action: _Action):
        if not isinstance(action, int):
            action()
            return

        # What the step's check compares against: the widget the press started
        # from, and the game it started on -- which stays the last one seen
        # while the focus is inside that game's menu.
        self.before = self._focus()
        self.item = self._focused_item() or self.item
        self.pad.press(action)

    def _game_options(self):
        self.window.activate_action("win.game-options")

    def _remember_place(self):
        self.selected = self.window.sidebar.props.selected

    def _remember_sort(self):
        self.sort = STATE_SETTINGS.get_string("sort-mode")

    def _remember_group(self):
        self.group = self._group()

    def _remember_switch(self):
        focus = self._focus()
        self.switch = focus if isinstance(focus, Adw.SwitchRow) else None
        self.was_active = bool(self.switch and self.switch.props.active)

    def _drop_focus(self):
        self.window.props.focus_widget = None

    def _open_other(self):
        self.other = Gtk.Window(application=self.app, title="Other")
        self.other.present()

    def _close_other(self):
        if self.other:
            self.other.destroy()

    def _prompts(self) -> list[str]:
        # The text of every label in the prompt bar, buttons and actions alike.
        found: list[str] = []
        pending = [self.window.prompts.get_first_child()]

        while pending:
            if not (widget := pending.pop()):
                continue

            if isinstance(widget, Gtk.Label):
                found.append(widget.props.label)

            pending += [widget.get_first_child(), widget.get_next_sibling()]

        return found

    def _where(self) -> str:
        # What a failed step is reported with: enough to tell a focus that
        # went to the wrong widget from one that went to the wrong place.
        dialog = self.window.props.visible_dialog
        page = self.window.navigation_view.props.visible_page

        return (
            f"focus ended on {type(self._focus()).__name__}"
            f", dialog {type(dialog).__name__}"
            f", page {page.props.tag if page else None}"
        )

    def _focus(self) -> Gtk.Widget | None:
        return self.window.props.focus_widget

    def _focused_item(self) -> GameItem | None:
        if not (focus := self._focus()) or not focus.get_ancestor(Gtk.GridView):
            return None

        item = focus.get_first_child()
        return item if isinstance(item, GameItem) else None

    def _group(self) -> Gtk.Widget | None:
        focus = self._focus()
        return focus.get_ancestor(Adw.PreferencesGroup) if focus else None

    def _menu_open(self) -> bool:
        return bool(self.item and self.item.options.props.active)

    def _in(self, button: Gtk.MenuButton) -> bool:
        if not (focus := self._focus()) or not button.props.active:
            return False

        # And laid out. Which entry is "down" from another is worked out from
        # where they are, so a direction pressed before the menu has been
        # given a size -- sooner than any hand could -- goes somewhere else.
        return (
            focus.get_ancestor(Gtk.Popover) is button.props.popover
            and focus.get_width() > 0
        )

    def _in_menu(self) -> bool:
        return bool(self.item and self._in(self.item.options))

    def _in_main_menu(self) -> bool:
        return self._in(self.window.main_menu_button)

    def _in_search(self) -> bool:
        focus = self._focus()
        return bool(focus and focus.is_ancestor(self.window.search_entry))

    def _in_dialog(self, kind: type[Adw.Dialog]) -> bool:
        dialog = self.window.props.visible_dialog
        focus = self._focus()

        return isinstance(dialog, kind) and bool(focus and focus.is_ancestor(dialog))

    def _next(self):
        try:
            name, actions, passed = next(self._steps)
        except StopIteration:
            self._finish()
            return

        deadline = time.monotonic() + TIMEOUT

        def poll() -> bool:
            try:
                if passed():
                    self._next()
                    return GLib.SOURCE_REMOVE

                if time.monotonic() < deadline:
                    return GLib.SOURCE_CONTINUE

                _failures.append(f"{name}: {self._where()}")
            except Exception:  # noqa: BLE001
                _failures.append(f"{name}: {traceback.format_exc()}")

            self._finish()
            return GLib.SOURCE_REMOVE

        try:
            for action in actions:
                self._do(action)
        except Exception:  # noqa: BLE001
            _failures.append(f"{name}: {traceback.format_exc()}")
            self._finish()
            return

        # Polled rather than checked on the spot: a button's `activate` runs
        # its action a quarter of a second later, and neither the grid's first
        # allocation nor the compositor's idea of which window is active is
        # ours to schedule.
        GLib.timeout_add(10, poll)

    def _finish(self):
        self.window.destroy()
        self.app.quit()


def _probe(app: Application):
    # `do_activate` would present a window of its own.
    app.stop_emission_by_name("activate")

    try:
        _Probe(app)
    except Exception:  # noqa: BLE001
        _failures.append(traceback.format_exc())
        app.quit()


def main() -> int:
    """Run the probe and report through the exit status."""
    app = Application(
        # Without the id GTK has no resource base path, and the icons go.
        application_id=APP_ID,
        # Otherwise a Cartridges already running on this bus answers for us.
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    app.connect("activate", _probe)

    with GLibEventLoopPolicy():
        status = app.run([])

    for failure in _failures:
        sys.stderr.write(f"gamepad_window: {failure}\n")

    return 1 if _failures else status


if __name__ == "__main__":
    sys.exit(main())
