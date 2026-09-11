#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Start the installed app far enough to run `do_startup` -- where `sources.load()`
# and `collections.load()` run, and where a bad importer takes the whole app down
# -- then assert nothing raised. Then build the window, which `do_startup` never
# reaches and which is the only thing that proves the Blueprints still match the
# `Gtk.Template.Child` declarations in Python.
#
# `--gapplication-service` is handled generically by GApplication, so startup runs
# without presenting a window. A display is still needed for GTK to initialise.
#
# Usage: tests/smoke.sh            run against throwaway fixtures
#        tests/smoke.sh --keep     keep ./_fixtures afterwards for inspection

set -euo pipefail

cd "$(dirname "$0")/.."
root="$PWD"
install="$root/_install"
fixtures="$root/_fixtures"
log="$root/_build/smoke.log"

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

set +e
timeout 20 env \
    PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}" \
    GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas" \
    GSETTINGS_BACKEND=memory \
    XDG_DATA_HOME="$fixtures/data" \
    XDG_CONFIG_HOME="$fixtures/config" \
    XDG_CACHE_HOME="$fixtures/cache" \
    XDG_DATA_DIRS="$install/share:/usr/share" \
    "$install/bin/cartridges" --gapplication-service >"$log" 2>&1
status=$?
set -e

# GApplication exits on its inactivity timeout; `timeout` kills it at 20s (124).
# Both mean startup survived. Anything else is a real failure.
if [ "$status" -ne 0 ] && [ "$status" -ne 124 ]; then
    echo "tests/smoke.sh: app exited $status" >&2
    cat "$log" >&2
    exit 1
fi

if grep -q "Traceback" "$log"; then
    echo "tests/smoke.sh: traceback during startup" >&2
    cat "$log" >&2
    exit 1
fi

echo "smoke: startup clean (exit $status)"
[ -s "$log" ] && { echo "--- output ---"; cat "$log"; }

# Stage two: instantiate the window. Run the probe by path, not `-m`: `-m` would
# put the repo root on `sys.path` ahead of everything, and the *source*
# `cartridges/` there has no `config.py` and no registered GResources.
wlog="$root/_build/smoke-window.log"
set +e
timeout 30 env \
    PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}" \
    GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas" \
    GSETTINGS_BACKEND=memory \
    XDG_DATA_HOME="$fixtures/data" \
    XDG_CONFIG_HOME="$fixtures/config" \
    XDG_CACHE_HOME="$fixtures/cache" \
    XDG_DATA_DIRS="$install/share:/usr/share" \
    /usr/bin/python3 "$root/tests/smoke_window.py" >"$wlog" 2>&1
wstatus=$?
set -e

if [ "$wstatus" -ne 0 ] || grep -q "Traceback\|CRITICAL" "$wlog"; then
    echo "tests/smoke.sh: building the window failed (exit $wstatus)" >&2
    cat "$wlog" >&2
    exit 1
fi

echo "smoke: window clean"
[ -s "$wlog" ] && { echo "--- output ---"; cat "$wlog"; }
exit 0
