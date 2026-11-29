# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Present the real `Window` and work a game's options menu from a controller.

`smoke_window.py` builds the window without presenting it, which is enough for
templates and not enough for this: the grid makes no children until it is
allocated, a popover cannot open over a surface that is not there, and where
the focus goes when one closes is decided by GTK as it happens. So this one is
presented -- on a compositor of its own, which `tests/smoke.sh` starts headless
so nothing ever appears on the developer's screen.

No controller is involved. `Gamepad` is handed the button codes one would
send, which runs everything from the button mapping down.

Run it through `tests/smoke.sh`, which supplies the isolated environment.
"""

import sys
import time
import traceback
from collections.abc import Callable
from typing import Any, cast

import gi

# `cartridges/__init__.py` pins these too, but import sorting puts it after
# `gi.repository`, and by then GI has already picked a version and warned.
gi.require_versions({"Gtk": "4.0", "Adw": "1"})

from gi.events import GLibEventLoopPolicy
from gi.repository import Gio, GLib, Gtk

from cartridges import collections
from cartridges.application import Application
from cartridges.collections import Collection
from cartridges.config import APP_ID
from cartridges.gamepads import Gamepad
from cartridges.ui.collections import CollectionButton
from cartridges.ui.game_item import GameItem
from cartridges.ui.window import Window

# What evdev calls the buttons, as `Gamepad._on_button_press_event` reads them.
RETURN, OPTIONS = 305, 315
UP, DOWN, RIGHT = 544, 545, 547

# Long enough for a loaded machine, short enough that a step which is never
# going to pass does not look like a hang.
TIMEOUT = 5.0

# What a step is called, the buttons it presses, and whether it has worked.
type _Step = tuple[str, tuple[int, ...], Callable[[], bool]]

_failures: list[str] = []


class _Press:
    """A button press, as much of a `Manette.Event` as the handler looks at."""

    def __init__(self, button: int):
        self._button = button

    def get_button(self) -> tuple[bool, int]:
        return True, self._button


class _Probe:
    def __init__(self, app: Application):
        self.app = app
        self.window = Window(application=app)
        self.window.present()

        self.pad = Gamepad()
        self.item: GameItem | None = None
        self.before: Gtk.Widget | None = None

        # Otherwise the menu has no collection buttons, and closing it from one
        # of them is the case that used to hand the focus to the wrong game.
        collections.model.append(Collection(name="Smoke"))

        self._steps = iter(self._plan())
        self._next()

    def _plan(self) -> tuple[_Step, ...]:
        return (
            (
                "a game in the grid takes the focus",
                (),
                # Asked for again on every poll: the grid has no children to
                # give the focus to until it has been allocated.
                lambda: self.window.grid.grab_focus() and bool(self._focused_item()),
            ),
            (
                "the options button opens the menu and the focus goes into it",
                (OPTIONS,),
                lambda: self._menu_open() and self._in_menu(),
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
                "up from the first entry wraps round to the collections",
                (OPTIONS, UP),
                lambda: isinstance(self._focus(), CollectionButton),
            ),
            (
                "closing from a collection button still leaves the same game focused",
                (RETURN,),
                lambda: not self._menu_open() and self._focused_item() is self.item,
            ),
        )

    def _press(self, button: int):
        # What the step's check compares against: the widget the press started
        # from, and the game it started on -- which stays the last one seen
        # while the focus is inside that game's menu.
        self.before = self._focus()
        self.item = self._focused_item() or self.item

        self.pad._on_button_press_event(  # noqa: SLF001
            cast("Any", None), cast("Any", _Press(button))
        )

    def _focus(self) -> Gtk.Widget | None:
        return self.window.props.focus_widget

    def _focused_item(self) -> GameItem | None:
        if not (focus := self._focus()) or not focus.get_ancestor(Gtk.GridView):
            return None

        item = focus.get_first_child()
        return item if isinstance(item, GameItem) else None

    def _menu_open(self) -> bool:
        return bool(self.item and self.item.options.props.active)

    def _in_menu(self) -> bool:
        if not (focus := self._focus()) or not self.item:
            return False

        return focus.get_ancestor(Gtk.Popover) is self.item.options.props.popover

    def _next(self):
        try:
            name, buttons, passed = next(self._steps)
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

                focus = self._focus()
                _failures.append(f"{name}: focus ended on {type(focus).__name__}")
            except Exception:  # noqa: BLE001
                _failures.append(f"{name}: {traceback.format_exc()}")

            self._finish()
            return GLib.SOURCE_REMOVE

        try:
            for button in buttons:
                self._press(button)
        except Exception:  # noqa: BLE001
            _failures.append(f"{name}: {traceback.format_exc()}")
            self._finish()
            return

        # Polled rather than checked on the spot: a button's `activate` runs
        # its action a quarter of a second later, and the grid's first
        # allocation is not ours to schedule either.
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
