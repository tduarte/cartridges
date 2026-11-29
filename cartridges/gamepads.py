# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

from collections.abc import Generator
from typing import TYPE_CHECKING, Any, cast

from gi.repository import Gio, GLib, GObject, Gtk, Manette

if TYPE_CHECKING:
    from .ui.window import Window

STICK_DEADZONE = 0.5
REPEAT_DELAY = 280


def get_gamepad_navigable_ancestor(target_widget: Gtk.Widget) -> Gtk.Widget | None:
    """Return first ancestor widget with the GamepadNavigable mixin.

    Relative to target_widget. Return value can be None.
    """
    if not (widget := target_widget):
        return None

    while not isinstance(widget, GamepadNavigable):
        if not (widget := widget.props.parent):
            return None

    return widget


def toggle_menu(button: Gtk.MenuButton):
    """Open the menu of `button` and put the focus in it, or close it again.

    For input that has no pointer and no keyboard. A popover opened by
    neither is not always given the focus, and where it is not, every
    direction pressed afterwards moves through whatever is behind an open
    menu while nothing reaches the menu itself.
    """
    if button.props.active:
        button.popdown()
        return

    button.popup()

    popover = button.props.popover
    if popover and not popover.get_focus_child():
        popover.child_focus(Gtk.DirectionType.TAB_FORWARD)


def activate(widget: Gtk.Widget):
    """Activate `widget`, as the activate button does.

    A menu button is opened through `toggle_menu` rather than activated, so
    that the focus follows into its menu. Not from inside a menu, though: a
    popover's parent is the button it hangs off, so everything in one has a
    menu button for an ancestor.
    """
    if not widget.get_ancestor(Gtk.Popover) and (
        button := widget.get_ancestor(Gtk.MenuButton)
    ):
        toggle_menu(button)
        return

    widget.activate()


class GamepadNavigable:
    """Abstract class for focused widgets to handle forwarded controller input."""

    def move_focus(self, direction: Gtk.DirectionType):
        """Change the focused widget for the given direction."""

    def activate_button_pressed(self):
        """Trigger action when lowest button is pressed (A on XBox Controllers)."""

    def return_button_pressed(self):
        """Trigger action when right-most button is pressed (B on XBox Controllers)."""

    def filter_button_pressed(self):
        """Trigger action when top button is pressed (Y on XBox Controllers)."""

    def secondary_button_pressed(self):
        """Trigger action when left-most button is pressed (X on XBox Controllers)."""

    def options_button_pressed(self):
        """Trigger action when the menu button is pressed (Start on XBox Controllers).

        The button every console's own shell opens a tile's menu with: Menu on
        an Xbox pad, Options on a PlayStation one, + on a Nintendo one.
        """

    def menu_button_pressed(self):
        """Trigger action when the view button is pressed (Back on XBox Controllers).

        The one beside the options button: View on an Xbox pad, Create or
        Share on a PlayStation one, - on a Nintendo one.
        """

    def switch_button_pressed(self, step: int):
        """Trigger action when a shoulder button is pressed.

        `step` is -1 for the left one and 1 for the right.
        """


class Gamepad(GObject.Object):
    """Data class for gamepad, including UI navigation."""

    __gtype_name__ = __qualname__

    window: "Window"
    device = GObject.Property(type=Manette.Device)

    def __init__(self, device: Manette.Device | None = None, **kwargs: Any):
        super().__init__(**kwargs)

        self._allowed_inputs = {
            Gtk.DirectionType.UP,
            Gtk.DirectionType.DOWN,
            Gtk.DirectionType.LEFT,
            Gtk.DirectionType.RIGHT,
        }

        self._device_signals = GObject.SignalGroup(target_type=Manette.Device)
        self._device_signals.connect_closure(
            "button-press-event", self._on_button_press_event, after=False
        )
        self._device_signals.connect_closure(
            "absolute-axis-event", self._on_analog_axis_event, after=False
        )

        self.bind_property("device", self._device_signals, "target")

        self.device = device

    @staticmethod
    def _get_rtl_direction(
        a: Gtk.DirectionType, b: Gtk.DirectionType
    ) -> Gtk.DirectionType:
        return a if Gtk.Widget.get_default_direction() == Gtk.TextDirection.RTL else b

    def _lock_input(self, direction: Gtk.DirectionType):
        self._allowed_inputs.remove(direction)
        GLib.timeout_add(REPEAT_DELAY, lambda *_: self._allowed_inputs.add(direction))

    def _on_button_press_event(self, _device: Manette.Device, event: Manette.Event):
        _success, button = event.get_button()
        self.press(button)

    def press(self, button: int):
        """Act on a button, named by its evdev code.

        Everything a real press does from the mapping down, which is what lets
        `tests/gamepad_window.py` work the window with no controller attached.
        """
        if not (navigable := self._navigable()):
            return

        match button:  # Xbox / Nintendo / PlayStation
            case 304:  # A / B / Circle
                navigable.activate_button_pressed()
            case 305:  # B / A / Cross
                navigable.return_button_pressed()
            case 307:  # Y / X / Triangle
                navigable.filter_button_pressed()
            case 308:  # X / Y / Square
                navigable.secondary_button_pressed()
            case 310:  # Left Shoulder Button
                navigable.switch_button_pressed(-1)
            case 311:  # Right Shoulder Button
                navigable.switch_button_pressed(1)
            case 314:  # Back / - / Share
                navigable.menu_button_pressed()
            case 315:  # Start / + / Options
                navigable.options_button_pressed()
            case 544:
                navigable.move_focus(Gtk.DirectionType.UP)
            case 545:
                navigable.move_focus(Gtk.DirectionType.DOWN)
            case 546:
                navigable.move_focus(Gtk.DirectionType.LEFT)
            case 547:
                navigable.move_focus(Gtk.DirectionType.RIGHT)

    def _navigable(self) -> GamepadNavigable | None:
        window = self.window

        # A controller is read from the device, not through the window, so
        # nothing stops its input arriving while the window is in the
        # background -- where a button meant for the game being played would
        # launch another one.
        if not window.props.is_active:
            return None

        window.gamepad_active = True

        # With the focus nowhere, the window itself: it knows where to put it.
        focus_widget = window.props.focus_widget
        return cast(
            "GamepadNavigable",
            (focus_widget and get_gamepad_navigable_ancestor(focus_widget)) or window,
        )

    def _on_analog_axis_event(self, _device: Manette.Device, event: Manette.Event):
        _, axis, value = event.get_absolute()
        if abs(value) < STICK_DEADZONE:
            return

        match axis:
            case 0:
                direction = (
                    Gtk.DirectionType.LEFT if value < 0 else Gtk.DirectionType.RIGHT
                )
            case 1:
                direction = (
                    Gtk.DirectionType.UP if value < 0 else Gtk.DirectionType.DOWN
                )
            case _:
                return

        if direction in self._allowed_inputs and (navigable := self._navigable()):
            self._lock_input(direction)
            navigable.move_focus(direction)


def _iterate_devices() -> Generator[Gamepad]:
    monitor_iter = monitor.iterate()
    has_next = True
    while has_next:
        has_next, device = monitor_iter.next()
        if device:
            yield Gamepad(device)


def _remove_device(device: Manette.Device):
    pos = next(pos for pos, gamepad in enumerate(model) if gamepad.device == device)
    model.remove(pos)


def _update_window_style(model: Gio.ListStore[Gamepad]):
    if model.props.n_items > 0:
        Gamepad.window.add_css_class("controller-connected")
    else:
        Gamepad.window.remove_css_class("controller-connected")


def setup_monitor():
    """Connect monitor to device connect/disconnect signals."""
    monitor.connect(
        "device-connected",
        lambda _, device: model.append(Gamepad(device)),
    )
    monitor.connect("device-disconnected", lambda _, device: _remove_device(device))
    model.splice(0, 0, tuple(_iterate_devices()))


monitor = Manette.Monitor()
model = Gio.ListStore(item_type=Gamepad)
model.connect("items-changed", lambda model, *_: _update_window_style(model))
