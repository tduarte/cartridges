#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Four things `unittest` cannot check, in order:
#
#   1. `do_startup` -- where `sources.load()` and `collections.load()` run, and
#      where a bad importer takes the whole app down.
#   2. Building the window, which `do_startup` never reaches. This is the only
#      check that a `.blp` still matches the `Gtk.Template.Child` declarations
#      in Python; a mismatch is a `Gtk-CRITICAL` and a `None` child, not an
#      import error.
#   3. That a corrupt launcher database is survivable end to end, not just
#      inside `Source.__init__`.
#   4. Working a game's options menu from a controller, which needs the window
#      presented -- `gamepad_window.py`, on a headless Weston started here.
#
# `--gapplication-service` is handled generically by GApplication, so stage one
# runs without presenting a window, and `smoke_window.py` builds the window
# without presenting it either. A display is still needed for GTK to initialise.
#
# Usage: tests/smoke.sh            run against throwaway fixtures
#        tests/smoke.sh --keep     keep ./_fixtures afterwards for inspection

set -euo pipefail

cd "$(dirname "$0")/.."
root="$PWD"
install="$root/_install"
fixtures="$root/_fixtures"
applog="$fixtures/cache/cartridges/logs/cartridges.log"

# shellcheck source=tests/bus.sh
. "$root/tests/bus.sh"

[ -x "$install/bin/cartridges" ] || {
    echo "tests/smoke.sh: not installed yet. Run tests/run.sh first." >&2
    exit 1
}

if [ "${1:-}" != "--keep" ] && [ -z "${CARTRIDGES_PRIVATE_BUS:-}" ]; then
    rm -rf "$fixtures"
fi
mkdir -p "$fixtures"/{data,config,cache,runtime,data-dirs,home}
chmod 700 "$fixtures/runtime"

# Nothing here needs an activatable service: the app owns its name directly.
# See `tests/bus.sh` for what that buys.
private_bus "$fixtures/bus.conf" "" "$@"

# `$fixtures/data-dirs` stands in for the system data directories, so the desktop
# source sees no real applications. Two things still have to come from the host:
# glycin's image loaders, which is how GTK 4.20+ decodes anything GDK reads, and
# the shared MIME database it sniffs formats with. Without them an SVG is
# "Unrecognized image file format" and the cover fallback cannot be tested.
for shared in mime glycin-loaders; do
    [ -e "/usr/share/$shared" ] && ln -sfn "/usr/share/$shared" "$fixtures/data-dirs/$shared"
done

site=$(echo "$install"/lib/python3.*/site-packages)

# isolated <timeout seconds> <console log level> <command...>
isolated() {
    local seconds="$1" loglevel="$2"
    shift 2
    # HOME too: `~/.steam`, `~/.var/app` and `~/Desktop` are outside every
    # XDG_*_HOME, so without it the check runs against the real library.
    timeout "$seconds" env \
        HOME="$fixtures/home" \
        PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}" \
        GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas" \
        GSETTINGS_BACKEND=memory \
        GTK_A11Y=none \
        LOGLEVEL="$loglevel" \
        XDG_DATA_HOME="$fixtures/data" \
        XDG_CONFIG_HOME="$fixtures/config" \
        XDG_CACHE_HOME="$fixtures/cache" \
        XDG_DATA_DIRS="$install/share:$fixtures/data-dirs" \
        "$@"
}

fail() {
    echo "tests/smoke.sh: $1" >&2
    shift
    for file in "$@"; do
        [ -s "$file" ] && { echo "--- $file ---" >&2; cat "$file" >&2; }
    done
    exit 1
}

# --- 1. startup ------------------------------------------------------------

log="$root/_build/smoke.log"
set +e
isolated 20 DEBUG "$install/bin/cartridges" --gapplication-service >"$log" 2>&1
status=$?
set -e

# GApplication exits on its inactivity timeout; `timeout` kills it at 20s (124).
# Both mean startup survived. Anything else is a real failure.
if [ "$status" -ne 0 ] && [ "$status" -ne 124 ]; then
    fail "app exited $status" "$log" "$applog"
fi
grep -q "Traceback" "$log" && fail "traceback during startup" "$log"
[ -s "$applog" ] || fail "no log file was written to $applog" "$log"
grep -q " ERROR " "$applog" && fail "error logged during startup" "$applog"

echo "smoke: startup clean (exit $status)"
[ -s "$log" ] && { echo "--- output ---"; cat "$log"; }

# --- 2. a corrupt launcher database, and the window ------------------------

# itch reads this with sqlite3, which raises `DatabaseError` -- not an
# `OSError`, so nothing in `Source.__init__` used to catch it and `do_startup`
# died with it, leaving no window at all.
mkdir -p "$fixtures/config/itch/db"
printf 'not a database' >"$fixtures/config/itch/db/butler.db"

# A game in the format the old app wrote. Startup has to read it back, put it in
# the "Added" source and make that sidebar item visible -- none of which used to
# happen, because nothing ever wrote one of these files in the first place.
mkdir -p "$fixtures/data/cartridges/games"
cat >"$fixtures/data/cartridges/games/imported_0.json" <<'JSON'
{
    "added": 1700000000,
    "blacklisted": false,
    "developer": "",
    "executable": "true",
    "game_id": "imported_0",
    "hidden": false,
    "last_played": 0,
    "name": "Smoke Fixture",
    "removed": false,
    "source": "imported",
    "version": 2.0
}
JSON

# A cover for it, in the format `cover.save` writes. The details page has to
# find it through `Source._get_games` for the staged-cover checks in the probe
# to mean anything: with no cover to fall back to, every branch of that binding
# looks alike.
mkdir -p "$fixtures/data/cartridges/covers"
python3 - "$fixtures/data/cartridges/covers/imported_0.tiff" <<'COVER'
import sys

from PIL import Image

Image.new("RGB", (200, 300), "darkgreen").save(sys.argv[1], compression="tiff_lzw")
COVER

# Run the probe by path, not `-m`: `-m` would put the repo root on `sys.path`
# ahead of everything, and the *source* `cartridges/` there has no `config.py`
# and no registered GResources. `LOGLEVEL=CRITICAL` keeps the handled error off
# stdout, so the traceback check below only sees unhandled ones.
wlog="$root/_build/smoke-window.log"
set +e
isolated 30 CRITICAL /usr/bin/python3 "$root/tests/smoke_window.py" >"$wlog" 2>&1
wstatus=$?
set -e

[ "$wstatus" -ne 0 ] && fail "building the window failed (exit $wstatus)" "$wlog" "$applog"
grep -q "Traceback\|CRITICAL" "$wlog" && fail "unhandled error building the window" "$wlog"
grep -q "Source 'itch' failed to load" "$applog" ||
    fail "the corrupt itch database was not reported" "$applog"

# Every source stores what it scanned on first sight, so a startup that found
# anything at all has written more than the file seeded above.
[ "$(ls -1 "$fixtures/data/cartridges/games" | wc -l)" -ge 1 ] ||
    fail "startup stored nothing" "$wlog"

echo "smoke: window clean, corrupt database survived, library restored"
[ -s "$wlog" ] && { echo "--- output ---"; cat "$wlog"; }

# --- 3. the options menu, from a controller --------------------------------

# The one stage that presents the window, because where the focus goes when a
# popover opens and closes is only decided on a mapped one. On a compositor of
# its own, headless, so it still never shows up on the developer's screen.
command -v weston >/dev/null || {
    echo "smoke: weston not found -- controller navigation was NOT checked" >&2
    exit 0
}

# More than one game, so that moving through the grid is a thing that can be
# seen to happen.
for index in 1 2; do
    sed -e "s/imported_0/imported_$index/" -e "s/Smoke Fixture/Smoke Fixture $index/" \
        "$fixtures/data/cartridges/games/imported_0.json" \
        >"$fixtures/data/cartridges/games/imported_$index.json"
done

socket="cartridges-smoke-$$"
weston --backend=headless --width=1000 --height=700 --socket="$socket" \
    >"$root/_build/smoke-weston.log" 2>&1 &
weston=$!
trap 'kill "$weston" 2>/dev/null || true' EXIT

for _ in $(seq 50); do
    [ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/$socket" ] && break
    sleep 0.1
done
[ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/$socket" ] ||
    fail "weston did not start" "$root/_build/smoke-weston.log"

# `GSK_RENDERER=cairo`: nothing here looks at a pixel, and the headless
# compositor has no GPU to offer, which GTK otherwise says at length.
glog="$root/_build/smoke-gamepad.log"
set +e
isolated 60 CRITICAL env GDK_BACKEND=wayland WAYLAND_DISPLAY="$socket" GSK_RENDERER=cairo \
    /usr/bin/python3 "$root/tests/gamepad_window.py" >"$glog" 2>&1
gstatus=$?
set -e

[ "$gstatus" -ne 0 ] && fail "controller navigation failed (exit $gstatus)" "$glog" "$applog"

# One line is expected and is not ours: a headless Weston has no seat, and an
# autohide popover asks GDK to release a grab it could never take. Anything
# else at that level is a real one.
grep -v "gdk_seat_ungrab: assertion 'GDK_IS_SEAT (seat)' failed" "$glog" |
    grep -q "Traceback\|CRITICAL" && fail "unhandled error under the controller" "$glog"

echo "smoke: options menu opens, moves and closes from a controller"
exit 0
