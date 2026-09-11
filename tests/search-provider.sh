#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# The GNOME Shell search provider, and the two command-line options it calls
# back into. Neither is reachable from `unittest`: the provider is a separate
# process the session bus activates, and it deliberately does not import the
# app, so nothing about it is exercised by importing `cartridges`.
#
# Everything here runs on a private bus from `dbus-run-session`, so activation
# is the real thing -- the `.service` file is found, the process is spawned,
# and the name appears -- without ever touching the user's own session, and
# without a Shell restart.
#
# Usage: tests/search-provider.sh

set -euo pipefail

cd "$(dirname "$0")/.."
root="$PWD"
install="$root/_install"
fixtures="$root/_fixtures/search-provider"

[ -x "$install/libexec/cartridges-search-provider" ] || {
    echo "tests/search-provider.sh: not installed yet. Run tests/run.sh first." >&2
    exit 1
}

rm -rf "$fixtures"
mkdir -p "$fixtures"/{data/cartridges/games,data/cartridges/covers,config,cache,home,data-dirs}

# The cover is read with GdkPixbuf, which on GTK 4.20+ systems decodes through
# glycin -- so it needs glycin's loaders and the shared MIME database it sniffs
# formats with. A real session has both on `XDG_DATA_DIRS`; this one has to be
# given them, or every cover is "Couldn’t recognize the image file format".
for shared in mime glycin-loaders; do
    [ -e "/usr/share/$shared" ] && ln -sfn "/usr/share/$shared" "$fixtures/data-dirs/$shared"
done

# A bus that can activate exactly one thing: the provider, out of the install
# prefix. `dbus-run-session`'s stock configuration would pull in the standard
# session service directories instead, and a private bus that can reach
# `/usr/share/dbus-1/services` will start a second `xdg-desktop-portal` the
# moment anything asks one a question -- whose document portal then unmounts
# the real session's FUSE mount at `$XDG_RUNTIME_DIR/doc` on the way out,
# stopping every Flatpak on the machine from launching. Naming the one
# directory is both what makes activation real here and what keeps it
# contained.
cat >"$fixtures/bus.conf" <<EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <!-- Not under $fixtures: the re-entered run wipes that directory, and
       taking the socket with it is a bus nothing can connect to. -->
  <listen>unix:tmpdir=/tmp</listen>
  <servicedir>$install/share/dbus-1/services</servicedir>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
EOF

export HOME="$fixtures/home"
export XDG_DATA_HOME="$fixtures/data"
export XDG_CONFIG_HOME="$fixtures/config"
export XDG_CACHE_HOME="$fixtures/cache"
export XDG_DATA_DIRS="$install/share:$fixtures/data-dirs"
export GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas"
export GSETTINGS_BACKEND=memory
export PYTHONPATH="$(echo "$install"/lib/python3.*/site-packages)${PYTHONPATH:+:$PYTHONPATH}"

if [ -z "${CARTRIDGES_PRIVATE_BUS:-}" ]; then
    # Re-enter once on a bus of our own. Without this the provider would claim
    # its name on the developer's real session bus. The variable is what stops
    # the re-entered run from doing it all over again.
    exec dbus-run-session --config-file="$fixtures/bus.conf" -- \
        env CARTRIDGES_PRIVATE_BUS=1 "$0" "$@"
fi

games="$XDG_DATA_HOME/cartridges/games"
covers="$XDG_DATA_HOME/cartridges/covers"

fail() {
    echo "tests/search-provider.sh: $1" >&2
    exit 1
}

game() {
    # game <id> <name> <developer> <extra json>
    cat >"$games/$1.json" <<JSON
{
    "added": 1700000000,
    "blacklisted": false,
    "developer": "$3",
    "executable": "true",
    "game_id": "$1",
    "hidden": false,
    "last_played": 0,
    "name": "$2",
    "removed": false,
    "source": "imported",
    "version": 1.5${4:+,
    $4}
}
JSON
}

game imported_0 "Fixture Quest" "Fixture Softworks"
game imported_1 "Another Fixture" ""
game imported_2 "Hidden Fixture" "" '"hidden": true'
game imported_3 "Blacklisted Fixture" "" '"blacklisted": true'
game imported_4 "Removed Fixture" "" '"removed": true'

python3 - "$covers/imported_0.tiff" <<'COVER'
import sys

from PIL import Image

Image.new("RGB", (200, 300), "darkgreen").save(sys.argv[1], compression="tiff_lzw")
COVER

dest="co.tduarte.Cartridges.Devel.SearchProvider"
path="/co/tduarte/Cartridges/Devel/SearchProvider"

call() {
    local method="$1"
    shift
    timeout 20 gdbus call --session --dest "$dest" --object-path "$path" \
        --method "org.gnome.Shell.SearchProvider2.$method" "$@"
}

# --- 1. activation and searching ------------------------------------------

# The very first call is what activates the service, so this also proves the
# installed `.service` file names a runnable program.
results=$(call GetInitialResultSet '["fixture"]') || fail "GetInitialResultSet failed"

echo "$results" | grep -q "imported_0" || fail "the fixture game was not found: $results"
echo "$results" | grep -q "imported_1" || fail "a second match was missed: $results"

for excluded in imported_2 imported_3 imported_4; do
    echo "$results" | grep -q "$excluded" &&
        fail "$excluded should not be searchable: $results"
done

# The developer is searched as well as the name.
developer=$(call GetInitialResultSet '["softworks"]') || fail "developer search failed"
echo "$developer" | grep -q "imported_0" ||
    fail "the developer was not searched: $developer"

# A subsearch narrows within what is already on screen.
narrowed=$(call GetSubsearchResultSet '["fixture"]' '["quest"]') ||
    fail "GetSubsearchResultSet failed"
echo "$narrowed" | grep -q "imported_0" || fail "subsearch lost the match: $narrowed"
echo "$narrowed" | grep -q "imported_1" && fail "subsearch did not narrow: $narrowed"

# Nothing matching is an empty list, not an error.
empty=$(call GetInitialResultSet '["nothingmatchesthis"]') || fail "empty search failed"

echo "search-provider: activation and search clean"

# --- 2. result metadata ----------------------------------------------------

metas=$(call GetResultMetas '["imported_0", "imported_1"]') || fail "GetResultMetas failed"

echo "$metas" | grep -q "Fixture Quest" || fail "no name in the metas: $metas"
echo "$metas" | grep -q "Fixture Softworks" ||
    fail "the developer is not the description: $metas"
echo "$metas" | grep -q "icon-data" || fail "the cover was not read: $metas"

# The second game has no cover and no developer, and must still come back.
echo "$metas" | grep -q "Another Fixture" || fail "a coverless game was dropped: $metas"

# An id the provider has never seen is skipped, not fatal.
call GetResultMetas '["imported_0", "does_not_exist"]' >/dev/null ||
    fail "an unknown id broke GetResultMetas"

echo "search-provider: metadata clean, cover read as icon-data"

# --- 3. the command line the provider calls back into ---------------------

# `--launch` has to run the game and exit without ever presenting a window --
# it is answered in `do_handle_local_options`, before the app starts.
before=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['last_played'])" \
    "$games/imported_0.json")
[ "$before" = "0" ] || fail "the fixture already has a last_played"

timeout 20 "$install/bin/cartridges" --launch imported_0 ||
    fail "--launch exited non-zero"

after=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['last_played'])" \
    "$games/imported_0.json")
[ "$after" != "0" ] || fail "--launch did not record last_played"

# An id with no file is an error, not a crash or a window.
timeout 20 "$install/bin/cartridges" --launch no_such_game &&
    fail "--launch accepted an unknown id"

echo "search-provider: --launch runs the game and records it"
exit 0
