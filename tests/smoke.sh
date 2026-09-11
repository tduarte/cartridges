#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Three things `unittest` cannot check, in order:
#
#   1. `do_startup` -- where `sources.load()` and `collections.load()` run, and
#      where a bad importer takes the whole app down.
#   2. Building the window, which `do_startup` never reaches. This is the only
#      check that a `.blp` still matches the `Gtk.Template.Child` declarations
#      in Python; a mismatch is a `Gtk-CRITICAL` and a `None` child, not an
#      import error.
#   3. That a corrupt launcher database is survivable end to end, not just
#      inside `Source.__init__`.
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

[ -x "$install/bin/cartridges" ] || {
    echo "tests/smoke.sh: not installed yet. Run tests/run.sh first." >&2
    exit 1
}

if [ "${1:-}" != "--keep" ]; then
    rm -rf "$fixtures"
fi
mkdir -p "$fixtures"/{data,config,cache,runtime}
chmod 700 "$fixtures/runtime"

site=$(echo "$install"/lib/python3.*/site-packages)

# isolated <timeout seconds> <console log level> <command...>
isolated() {
    local seconds="$1" loglevel="$2"
    shift 2
    timeout "$seconds" env \
        PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}" \
        GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas" \
        GSETTINGS_BACKEND=memory \
        LOGLEVEL="$loglevel" \
        XDG_DATA_HOME="$fixtures/data" \
        XDG_CONFIG_HOME="$fixtures/config" \
        XDG_CACHE_HOME="$fixtures/cache" \
        XDG_DATA_DIRS="$install/share:/usr/share" \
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

echo "smoke: window clean, corrupt database survived"
[ -s "$wlog" ] && { echo "--- output ---"; cat "$wlog"; }
exit 0
