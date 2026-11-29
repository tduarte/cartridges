#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Run a command on the headless display `smoke.sh` uses: one nothing is
# attached to, so the window never appears on the developer's screen, and on
# which it is nonetheless active, so the focus behaves as it does on a desk.
# For looking at a change -- see "Seeing what a change looks like" in
# CLAUDE.md -- and for trying anything that depends on where the focus goes.
#
# The command gets the display and a bus of its own, and nothing else: point
# `HOME` and the `XDG_*` directories at fixtures yourself, as `smoke.sh` does,
# or it reads the real library.
#
# Usage: tests/headless.sh <command...>

set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
logs="$root/_build/headless"

# shellcheck source=tests/bus.sh
. "$root/tests/bus.sh"
# shellcheck source=tests/display.sh
. "$root/tests/display.sh"

mkdir -p "$logs"
private_bus "$logs/bus.conf" "" "$@"

start_display "$logs" || {
    echo "tests/headless.sh: mutter not found. Run tests/deps.sh." >&2
    exit 1
}
trap stop_display EXIT

"${display[@]}" "$@"
