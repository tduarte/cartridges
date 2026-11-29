# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Give a headless mutter a keyboard, and hold it there until killed.

A headless compositor has a seat with nothing on it, and GTK does not call a
window active until a keyboard has entered it -- see `tests/display.sh` for
what that costs. mutter makes a virtual keyboard for a remote desktop session
the first time one is used, so this opens a session and presses a key, before
there is any window for the key to go to.

The session lasts as long as the connection that asked for it, which is why
this stays running rather than returning.
"""

from gi.repository import Gio, GLib

_NAME = "org.gnome.Mutter.RemoteDesktop"
_PATH = "/org/gnome/Mutter/RemoteDesktop"

# evdev's `KEY_LEFTSHIFT`: a key that does nothing on its own.
_KEY = 42


def _call(
    bus: Gio.DBusConnection,
    path: str,
    interface: str,
    method: str,
    arguments: GLib.Variant | None = None,
) -> GLib.Variant:
    return bus.call_sync(
        _NAME, path, interface, method, arguments, None, Gio.DBusCallFlags.NONE, 5000
    )


def main():
    """Open the session, press the key, and wait."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)

    (session,) = _call(bus, _PATH, _NAME, "CreateSession").unpack()
    _call(bus, session, f"{_NAME}.Session", "Start")

    for pressed in True, False:
        _call(
            bus,
            session,
            f"{_NAME}.Session",
            "NotifyKeyboardKeycode",
            GLib.Variant("(ub)", (_KEY, pressed)),
        )

    # What `display.sh` waits for.
    print("ready", flush=True)  # noqa: T201
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
