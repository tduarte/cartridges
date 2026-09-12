#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte
#
# Build Cartridges into a repo-local prefix and run the test suite against it.
#
# The app cannot be imported from a source checkout: `cartridges/config.py` and
# the GResource bundles only exist once Meson has installed them. So this
# installs into ./_install and runs everything from there, with every XDG
# directory redirected at ./_fixtures and GSettings pinned to the memory backend
# so a test run can never touch the user's real library or dconf.
#
# Usage: tests/run.sh [unittest args...]   e.g. tests/run.sh tests.test_smoke

set -euo pipefail

cd "$(dirname "$0")/.."
root="$PWD"

build="$root/_build"
install="$root/_install"
fixtures="$root/_fixtures"
tools="$build/.tools"

# Meson, Ninja and blueprint-compiler come from `uv`, but the venv must NOT go on
# PATH wholesale: Meson's `find_installation('python3')` resolves through PATH and
# its answer ends up in the installed launcher's shebang, and the interpreter we
# want is the system one, the only one with the distro's gi typelibs. So expose
# the three tools by symlink and leave python3 alone.
mkdir -p "$tools"
for tool in meson ninja blueprint-compiler; do
    if [ ! -e "$tools/$tool" ]; then
        path=$(command -v "$tool" || true)
        [ -n "$path" ] || path=$(ls "$root/.venv/bin/$tool" "$HOME/.local/bin/$tool" 2>/dev/null | head -1 || true)
        if [ -z "$path" ]; then
            echo "tests/run.sh: $tool not found. Run:" >&2
            echo "    uv tool install meson && uv tool install ninja && uv sync --group dev" >&2
            exit 1
        fi
        ln -sf "$path" "$tools/$tool"
    fi
done
export PATH="$tools:$PATH"

[ -f "$build/build.ninja" ] || meson setup "$build" --prefix="$install" -Dprofile=development
meson install -C "$build" --quiet
meson test -C "$build" --print-errorlogs

# POTFILES drift is the most repeated convention violation in this repo, and it
# is invisible until a translator notices. Check it on every run.
missing=0
while IFS= read -r file; do
    grep -qxF "$file" po/POTFILES.in || {
        echo "POTFILES.in: missing $file" >&2
        missing=1
    }
done < <(grep -rlE '(^|[^A-Za-z_])_\(' cartridges data \
    --include='*.py' --include='*.blp' --include='*.in' | sort)

# And the other way: a listed file that has gone away is a hard `xgettext`
# error, and no gate runs `xgettext` -- `cartridges-pot` is a target somebody
# has to ask for -- so it would otherwise surface as a broken release build.
#
# Existence only. A listed file with nothing in it is not an error and not
# always even true: `xgettext` extracts from the `.desktop`, gschema and
# metainfo templates by their own rules rather than by `_()`, so a file can
# contribute seven strings while containing no gettext call at all.
while IFS= read -r file; do
    [ -n "$file" ] || continue
    case "$file" in \#*) continue ;; esac

    [ -e "$file" ] || {
        echo "POTFILES.in: $file no longer exists" >&2
        missing=1
    }
done < po/POTFILES.in

[ "$missing" -eq 0 ] || exit 1

rm -rf "$fixtures"
mkdir -p "$fixtures"/{data,config,cache,runtime,data-dirs,home}
chmod 700 "$fixtures/runtime"

# `$fixtures/data-dirs` stands in for the system data directories, so the desktop
# source sees no real applications. Two things still have to come from the host:
# glycin's image loaders, which is how GTK 4.20+ decodes anything GDK reads, and
# the shared MIME database it sniffs formats with. Without them an SVG is
# "Unrecognized image file format" and the cover fallback cannot be tested.
for shared in mime glycin-loaders; do
    [ -e "/usr/share/$shared" ] && ln -sfn "/usr/share/$shared" "$fixtures/data-dirs/$shared"
done

site=$(echo "$install"/lib/python3.*/site-packages)

# Run from a staging directory rather than the repo root. `python -m unittest`
# puts its working directory first on sys.path, and from the repo root that means
# the *source* `cartridges/` shadows the installed package -- which has no
# `config.py` and no registered GResources. The staging dir holds nothing but a
# symlink to `tests/`, so `import cartridges` falls through to PYTHONPATH.
stage="$build/.stage"
mkdir -p "$stage"
ln -sfn "$root/tests" "$stage/tests"
cd "$stage"

if [ "$#" -eq 0 ]; then
    set -- discover -s tests -t .
fi

# HOME as well as the XDG variables. Several source modules resolve paths that
# XDG_DATA_HOME does not cover -- `~/.steam`, `~/.var/app`, `~/Desktop` -- and
# without this a test run reads (and, now that games are stored, mirrors) the
# real library sitting in the developer's home directory.
exec env \
    HOME="$fixtures/home" \
    PYTHONPATH="$site${PYTHONPATH:+:$PYTHONPATH}" \
    GSETTINGS_SCHEMA_DIR="$install/share/glib-2.0/schemas" \
    GSETTINGS_BACKEND=memory \
    XDG_DATA_HOME="$fixtures/data" \
    XDG_CONFIG_HOME="$fixtures/config" \
    XDG_CACHE_HOME="$fixtures/cache" \
    XDG_RUNTIME_DIR="$fixtures/runtime" \
    XDG_DATA_DIRS="$install/share:$fixtures/data-dirs" \
    /usr/bin/python3 -m unittest "$@"
