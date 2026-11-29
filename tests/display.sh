# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# shellcheck shell=bash
#
# A headless display on which a window is *active*. Sourced by `smoke.sh` and
# `headless.sh`; not runnable.
#
# Any headless compositor will draw a window. What most of them will not do is
# give it the keyboard, because they have no keyboard to give: a headless Weston
# has no seat at all, and a headless mutter has one with nothing on it. GTK
# only calls a window active once a keyboard has entered it, and until then
# `has-focus` is false on every widget in it -- which is not cosmetic. A list
# box asks the focused row whether it has the focus before it moves on from it,
# so on such a display the arrow keys do nothing in a list, and a check of
# where the focus goes is a check of something no user will ever see.
#
# So this is mutter, plus `seat.py` holding a virtual keyboard open on it.

# start_display <log directory>
#
# Sets `display`, the words to put in front of a command to run it there.
# Returns 1, having started nothing, when there is no mutter.
start_display() {
    local logs=$1 socket="cartridges-$$"
    local runtime="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

    # mutter claims `org.gnome.Mutter.*`, which on the developer's own bus are
    # the names their desktop is already answering to.
    [ -n "${CARTRIDGES_PRIVATE_BUS:-}" ] || {
        echo "tests: start_display needs the bus from private_bus first" >&2
        exit 1
    }

    command -v mutter >/dev/null || return 1

    # The memory backend, so that it is the same compositor on every machine
    # rather than one configured by whoever is logged in. And the system's own
    # data directories, whatever the caller has pointed the app's at: mutter
    # aborts without the desktop schemas, which no fixture tree holds.
    env -u GSETTINGS_SCHEMA_DIR GSETTINGS_BACKEND=memory XDG_DATA_DIRS=/usr/share \
        mutter --headless --wayland --no-x11 \
        --virtual-monitor 1000x700 --wayland-display "$socket" \
        >"$logs/display.log" 2>&1 &
    _display_pid=$!

    for _ in $(seq 100); do
        [ -S "$runtime/$socket" ] && break
        sleep 0.1
    done
    [ -S "$runtime/$socket" ] || {
        echo "tests: mutter did not start" >&2
        cat "$logs/display.log" >&2
        exit 1
    }

    /usr/bin/python3 "$(dirname "${BASH_SOURCE[0]}")/seat.py" >"$logs/seat.log" 2>&1 &
    _seat_pid=$!

    for _ in $(seq 100); do
        grep -qs "ready" "$logs/seat.log" && break
        sleep 0.1
    done
    grep -qs "ready" "$logs/seat.log" || {
        echo "tests: the display was given no keyboard" >&2
        cat "$logs/seat.log" "$logs/display.log" >&2
        exit 1
    }

    # `GSK_RENDERER=cairo`: there is no GPU behind it, which GTK otherwise
    # says at length, and nothing drawn here needs one.
    display=(env GDK_BACKEND=wayland WAYLAND_DISPLAY="$socket" GSK_RENDERER=cairo)
}

stop_display() {
    kill "${_seat_pid:-}" "${_display_pid:-}" 2>/dev/null || true
}
