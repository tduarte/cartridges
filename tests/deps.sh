#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Install everything the gates need, on Fedora. One list, because there were
# about to be two: the development box and the CI runner are the same Fedora
# release on purpose, and a package one of them has and the other lacks is a
# gate that passes in one place only.
#
# Usage: sudo tests/deps.sh     as root, in the box or on a runner

set -euo pipefail

packages=(
    # Building and installing.
    meson ninja-build blueprint-compiler gettext glib2-devel
    desktop-file-utils appstream

    # Running the app: Python, its bindings, and what they bind.
    python3-gobject python3-pillow gtk4 libadwaita libmanette

    # Decoding covers. GTK 4.20+ reads images through glycin, which sniffs
    # formats with the shared MIME database; weak dependencies, so named.
    glycin-loaders shared-mime-info

    # `tests/bus.sh`, `tests/search-provider.sh`: a bus, and `gdbus` to call it.
    dbus-daemon dbus-tools

    # `tests/display.sh`: the only display a runner has, and the software
    # renderer it draws with where there is no GPU.
    mutter mesa-dri-drivers

    # The lint environment. `uv sync` builds PyGObject for the venv, and
    # pre-commit runs Pyright, Prettier and SVGO on Node.
    uv git gcc python3-devel cairo-devel cairo-gobject-devel
    gobject-introspection-devel nodejs-npm
)

dnf install -y "${packages[@]}"
