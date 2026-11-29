# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project context

Cartridges is a GTK4/libadwaita game launcher that aggregates games from other
launchers (Steam, Heroic, Lutris, itch, Legendary, desktop entries) plus
manually added ones. It continues a ground-up rewrite of a project whose
original is no longer maintained (see `README.md` for attribution).

- **`main` is the rewrite, and is the default branch.** Do all work here.
- **`archive/*` branches are frozen history** mirrored from the original project
  before it went away. Never push to them.
- Not everything in the rewrite is functional. Expect to finish half-wired features.

`archive/main` is the old, pre-rewrite codebase. It shares **no common ancestor**
with `main`, so never merge or rebase between the two — a merge would need
`--allow-unrelated-histories` and would union both trees into a doubled, broken
checkout. **Do not port code from it**: its original author called its quality
poor, and its `CONTRIBUTING.md` is stale (it documents Black/Pylint; the rewrite
uses Ruff/Pyright). It is useful only as a reference for *what features once
existed* — see "Known gaps" below.

Five archive branches **do** share history with `main` and carry unfinished work
that was never merged. Three have since been cherry-picked; the other two are
dead as patches and are reference only:

| Branch | Contents | Status |
| --- | --- | --- |
| `archive/rewrite-placeholder-list` | Inlines the "New Collection" button | ✅ picked |
| `archive/rewrite-controller-nav-widget-subclass` | Refactors gamepad nav into a `GamepadNavigable` base class | ✅ picked |
| `archive/waydroid-source` | Adds a Waydroid source, with icon | ✅ picked (`a8665ac` skipped — already on `main` as `60bd929`) |
| `archive/rewrite-save-game-edits` | Persists game edits to disk — wires up the unused `Game.save()` | ⚠️ too stale to apply; its shape reimplemented instead |
| `archive/rewrite-template` | Template/closure handling, incl. variadic callbacks | 🚫 never attempt |

`archive/rewrite-template` is the one to leave alone: `main` solved the same
problem differently in `ff77525` (the `closures.add` decorator), and 11 of its
14 files conflict.

Every **other** `archive/*` branch belongs to the pre-rewrite codebase and shares
no ancestor with `main` — same rules as `archive/main`, reference only. They hold
never-finished work on the old code: `dolphin-source`,
`RilicTheFox/dolphin-importer`, `yuzu-source`, `gamepad-support`,
`add-import-undo`, `retroarch-make-exec`, `City-busz/save-cover`, and the
`v1.4.X` release line.

The original project's release tags (`v1.x`–`v2.9.3`) are mirrored here too.

### The archived issue tracker

`docs/ISSUES-ARCHIVE.md` is a snapshot of the original project's 211 issues (43
open at the time of archival). The tracker is the only part of the old project
that could not be preserved in git, so treat that file as the record. Several
open issues describe gaps that still exist in the rewrite — cover art (#299),
RetroArch import (#276), GNOME search (#410), Waydroid (#371) — and are worth
reading before planning new work. They describe the old codebase, so they are
context, not a backlog.

## Commands

Builds and gates run in the `cartridges` distrobox, on the Fedora release whose
GNOME matches the Flatpak runtime (see "Flatpak build" below). Its toolchain
comes from `dnf`, so `meson`, `ninja` and `blueprint-compiler` resolve to the
box's `/usr/bin` and nothing goes on the host:

```bash
distrobox create -n cartridges -i registry.fedoraproject.org/fedora-toolbox:45 --yes
```

```bash
distrobox enter -n cartridges -T -- sudo "$PWD/tests/deps.sh"
```

`tests/deps.sh` is the one list of packages, and CI installs from it too. Add a
dependency there, not to either place that runs it.

Run every command below through
`distrobox enter -n cartridges -T -- bash -lc 'cd "$PWD" && …'`. `_build` and
`_install` bake in the interpreter that configured them, so delete both after
moving the box to a new Fedora release. Give `uv sync --group dev` the box's
`--python /usr/bin/python3`, or it builds PyGObject against a Python of its own.
Outside the box, the same tools come from `uv` instead:

```bash
uv tool install meson && uv tool install ninja && uv sync --group dev
```

```bash
meson setup _build -Dprofile=development && ninja -C _build install && cartridges
```

```bash
meson test -C _build
```

Lint, format, and typecheck run through pre-commit (Ruff with `select = ["ALL"]`,
Pyright in `strict` mode, plus blueprint/meson/prettier/svgo formatters):

```bash
.venv/bin/pre-commit run --all-files
```

None of those tools is on `PATH`, in the box or out of it: `pre-commit` and
`ruff` live in `.venv/bin`, and Pyright is not installed anywhere but
pre-commit's own node environment, so it can only be run through its hook.
Ruff on its own, for a faster loop:

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

```bash
.venv/bin/pre-commit run pyright --all-files
```

Ruff is pinned twice, to the same version — `pyproject.toml` for the venv and
`rev:` in `.pre-commit-config.yaml` for the hook — and the two have to move
together. With `select = ["ALL"]` a newer Ruff brings new rules, and with
`format.preview` it reformats what an older one left alone, so two versions
give two answers about the same tree.

### Verifying changes

`meson test` is validators only (desktop file, GSettings schema, AppStream). The
Python suite lives in `tests/` and runs through its own script, because the app
is not importable from a source checkout:

```bash
tests/run.sh
```

```bash
tests/run.sh tests.test_smoke.TestGameRoundTrip
```

`tests/run.sh` installs into `./_install`, runs `meson test`, checks `POTFILES.in`
for drift, and then runs `unittest` with `HOME`, every `XDG_*_HOME` and
`XDG_DATA_DIRS` redirected at `./_fixtures`, plus `GSETTINGS_BACKEND=memory`.
All of it is load-bearing: most paths in `cartridges/sources/__init__.py` derive
from `GLib.get_user_*_dir()`, but `~/.steam`, `~/.var/app` and `~/Desktop` come
straight off `Path.home()` — so without the `HOME` redirect a run reads the
developer's real library and, now that games are stored, mirrors it into the
fixture tree. `fixtures.guard_environment()` refuses to run if any of it is
missing, comparing `Path.home()` against the passwd entry.

Two details make the script work, and breaking either is silent:

- It runs from `_build/.stage`, not the repo root. `python -m unittest` puts its
  working directory first on `sys.path`, and from the repo root the *source*
  `cartridges/` shadows the installed package — which has no `config.py` and no
  registered GResources.
- It exposes `meson`/`ninja`/`blueprint-compiler` by symlink rather than putting
  `.venv/bin` on `PATH`. Meson resolves `find_installation('python3')` through
  `PATH` and bakes the answer into the installed launcher's shebang; the
  interpreter that must win is the system one, the only one with the distro's gi
  typelibs.

Write new tests against `tests/fixtures.py`: subclass `FixtureTestCase` (it wipes
the fixture tree per test and refuses to run outside the isolated environment),
build game JSON with `game_data()`/`write_game()`, synthesize covers with
`image()`/`animation()`, and wrap anything that reaches a source module in the
`application()` context manager — several of them call
`Gio.Application.get_default()` and crash on `None` headlessly.

Startup and the UI are not covered by `unittest`. `tests/smoke.sh` covers both,
and needs a display:

```bash
tests/smoke.sh
```

It runs three stages. First `--gapplication-service`, which reaches `do_startup`
— where `sources.load()` runs and where a single bad importer takes the whole
app down — without presenting a window. It is also the only stage that goes
through `__main__.py`, so it seeds a Legendary game whose cover has to be
fetched: without the asyncio loop `__main__.py` sets up, `create_asyncio_task`
raises "no running event loop" from inside the scan, and nothing else notices.
Then `tests/smoke_window.py`, which builds the real `Window` through the real
`Application` and destroys it without presenting it. **The second stage is the
only check that a `.blp` still matches the `Gtk.Template.Child` declarations in
Python**; a mismatch is a runtime `Gtk-CRITICAL` plus a `None` child, invisible
to every other gate.

The third stage is `tests/gamepad_window.py`, and it is the only one that
presents the window. It hands `Gamepad.press` the button codes a controller
would send and follows the focus through the grid, a game's menu, the main
menu, two dialogs and a trip to the background. None of that can be asked of an
unpresented window: the grid makes no children until it is allocated, and where
the focus lands when a popover or a dialog opens or closes is decided by GTK as
it happens.

All three run on a headless display the script starts for itself, so nothing
appears on the developer's screen and a CI runner, which has no display, runs
the same thing. **The display is mutter, with a virtual keyboard, and both
halves matter** — `tests/display.sh` starts it and says why at length. A
headless compositor has no keyboard to give a window, and GTK only calls a
window active once a keyboard has entered it. Until then `has-focus` is false
on every widget, and that is not cosmetic: a list box asks the focused row
whether it has the focus before moving on from it, so the arrow keys do nothing
in a list, and a controller is ignored outright. Weston's headless backend has
no seat at all, which is why this used to be Weston and no longer is — the
checks passed there and described a window no user has. `tests/seat.py` holds
the keyboard open through mutter's remote-desktop interface. Without `mutter`
the third stage is skipped, and says so.

A step in that probe that opens a menu waits for the menu to have a size before
pressing a direction in it. Which entry is "down" from another is worked out
from where they are, so a press that lands before the first layout goes
somewhere else. No hand is that fast; a test is.

The GNOME Shell search provider is a third process again, and has its own
script. It needs no display and no Shell restart:

```bash
tests/search-provider.sh
```

It re-executes itself under `dbus-run-session`, so the provider claims its name
on a bus that lasts as long as the run rather than on the developer's own, and
the first `gdbus call` is what activates it — which makes the installed
`.service` file part of what is tested. It also covers `--launch`, the option
the provider spawns when a result is picked.

Two environment details are load-bearing there, both the same trap `smoke.sh`
documents: `XDG_DATA_DIRS` has to be exported **before** `dbus-run-session`
starts, because `dbus-daemon` reads it once to find activatable services; and it
has to include `/usr/share`'s `mime` and `glycin-loaders`, or `GdkPixbuf` cannot
recognise a `.tiff` cover and every result comes back without its icon.

#### Never start a private bus that can activate services

`tests/bus.sh` is sourced by both scripts and is the only place a bus is
started. Its `private_bus` helper writes the config, re-runs the calling script
on it, and then **checks that the machine's document portal is still mounted**,
restarting it and failing the run if it is not. That check is the backstop; the
config is the actual fix, and **it is a safety measure, not a convenience.**

`dbus-run-session`'s stock configuration pulls in the standard session service
directories. A private bus that can reach `/usr/share/dbus-1/services` starts
a **second**
`xdg-desktop-portal` the first time GTK asks one a question — and the document
portal's FUSE mount at `$XDG_RUNTIME_DIR/doc` is **one fixed path shared by
every bus on the machine**. When the private bus ends and that second instance
exits, it unmounts the real session's, and **every Flatpak on the machine stops
launching** — `flatpak run` bind-mounts that path. Recovery is
`systemctl --user restart xdg-document-portal.service`.

Narrowing `XDG_DATA_DIRS` does **not** prevent this. The `.service` files carry
`SystemdService=`, so activation is handed to the user's own `systemd`, which
has the real bus address in its environment. Only a config with no
`<servicedir>` (`smoke.sh`) or exactly one (`search-provider.sh`, which needs
its own service activatable and nothing else) contains it.

So: **never run `dbus-run-session` by hand here.** If a check needs a bus, call
`private_bus` from `tests/bus.sh` — that is what it is for, and it is what puts
the portal back if any of this ever stops being enough. The symptom of getting
it wrong used to be invisible — both harnesses passed — and it was the
developer's desktop breaking half an hour later.

### CI

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`,
in two jobs: the three test scripts, and `pre-commit run --all-files`. Both run
in a `fedora:45` container and install from `tests/deps.sh`, so they are the
development box by another name.

The test job is `--privileged`, and has to be. GTK decodes images through
glycin, which starts every loader under bubblewrap, and bubblewrap makes
namespaces — which a container may not do by default. Without it nothing
decodes: the SVG fallback in `cover.convert` and every cover the search
provider reads fail, and the tests that look at one fail with them.

A change to the workflow can be rehearsed without pushing it. This is the test
job, near enough, from a clean copy of the tree:

```bash
podman run --rm --privileged -v ./:/src -w /src registry.fedoraproject.org/fedora:45 bash -c 'dnf install -y git && tests/deps.sh && tests/run.sh && tests/smoke.sh && tests/search-provider.sh'
```

Use a copy: it builds into `_build` and `_install` as root, with the
container's Python baked in. `pre-commit run --all-files` only looks at tracked
files, so a new file passes it locally until it is added — and then fails here.

### Seeing what a change looks like

Neither gate renders anything, and a design change has to be looked at. The way
that works on this machine is the headless display the smoke test uses, which
allocates and draws with nothing attached to it:

```bash
tests/headless.sh <command...>
```

It gives the command the display and a bus of its own and nothing else, so add
the usual fixture redirections, and take the picture from inside the app rather
than with a screenshot tool:

```python
paintable = Gtk.WidgetPaintable(widget=window)
snapshot = Gtk.Snapshot()
paintable.snapshot(snapshot, width, height)
renderer = window.get_native().get_renderer()
renderer.render_texture(snapshot.to_node(), None).save_to_png(path)
```

A popover is a surface of its own and is not in a picture of the window; take
one of the popover the same way. A dialog is in the window and is.

**Broadway does not work for this, for two separate reasons.** It only allocates
and draws while a browser page is attached, so the snapshot above returns `None`
there. And on GTK 4.22 `broadwayd` binds an *abstract* socket while the GDK
client connects to a *filesystem* path of the same name, so they never meet:
`-u <path>` makes the path socket but turns the HTTP server off, leaving nothing
for a browser to load.

Flatpak build. The manifest pins `runtime-version: 51`, which is on Flathub, so
no extra remote is needed — that runtime ships GTK 4.24, libadwaita 1.10,
PyGObject 3.58 and Python 3.14, which is every version this app requires and the
same GTK/libadwaita/PyGObject the gates run against in the `cartridges`
distrobox (`fedora-toolbox:45`). Move the pin and the box together, one GNOME
release at a time: Flathub keeps only the last couple of runtimes alive, and a
box a release behind the runtime tests against libraries no user has. The app's
own version follows the same number (`meson.build`, the metainfo `<release>`).
It used to pin `master`, which needs the `gnome-nightly` remote and moves without
warning:

```bash
flatpak-builder --user --install --force-clean _flatpak flatpak/co.tduarte.Cartridges.Devel.json
```

On this machine `flatpak-builder` is the `org.flatpak.Builder` Flatpak, not a
host binary, and that changes the command in two ways. The GNOME 51 SDK is in the
*user* installation, which the sandbox does not see unless `FLATPAK_USER_DIR`
points at it. And **never let it `--install`**: it installs with the `flatpak`
inside its own sandbox, which exports the launcher as `Exec=/app/bin/flatpak run
…` — a path that exists only in there, so GNOME drops the app from the grid while
`flatpak list` still shows it installed. Build into a repo, then install with the
host's `flatpak`:

```bash
flatpak run --env=FLATPAK_USER_DIR=$HOME/.local/share/flatpak --command=flatpak-builder org.flatpak.Builder --user --force-clean --repo=_flatpak-repo _flatpak flatpak/co.tduarte.Cartridges.Devel.json
```

```bash
flatpak --user install --reinstall -y ./_flatpak-repo co.tduarte.Cartridges.Devel
```

**The app cannot run from a source checkout.** `cartridges/__init__.py` loads its
GResource bundles from `cartridges.resources`, a directory that only exists after
`ninja install` writes the compiled `.gresource` files there. Always install
before running. Build with `-Dprofile=development` so the app ID becomes
`co.tduarte.Cartridges.Devel` and does not collide with a released install.

Requires bleeding-edge GNOME: GTK ≥ 4.20 (`Gtk.TryExpression`,
`Gtk.FilterListModel:watch-items`), libadwaita ≥ 1.9 (`Adw.Sidebar`,
`Adw.ShortcutsDialog`), PyGObject ≥ 3.52 (generic `Gio.ListModel[Game]`,
`gi.events`), Python ≥ 3.13.

## Architecture

### Bootstrap chain

`data/cartridges.in` (a `runpy` shim installed to `bindir`) → `cartridges/__main__.py`
→ `Application`. `cartridges/__init__.py` is where all global setup happens as an
import side effect: `gi.require_versions`, gettext binding, the `DATA_DIR` /
`SETTINGS` / `STATE_SETTINGS` globals, and GResource registration. Importing
anything from `cartridges` triggers it.

`config.py` is generated by Meson from `config.py.in` (`APP_ID`, `PREFIX`,
`PROFILE`, `LOCALEDIR`); `config.pyi` is the hand-written stub that keeps Pyright
happy in a non-built tree.

### The PREFIX convention

`PREFIX` (`/co/tduarte/Cartridges`, or `.../Devel`) is deliberately identical to
the GResource prefix *and* to the `resource-base-path` that `GtkApplication`
derives from the app ID. That makes the "automatic resources" of GTK and
libadwaita kick in, so several things work with **no wiring code at all**:

- `ui/style.css` is loaded as the app stylesheet by `AdwApplication`.
- `ui/shortcuts-dialog.ui` backs the `app.shortcuts` action referenced in
  `window.blp` (plus a Ctrl+? accel), even though no Python defines that action.
  This only works because the Blueprint's root object is an `Adw.ShortcutsDialog`
  with the ID `shortcuts_dialog` — libadwaita looks it up by that exact name.
- `data/icons/*.svg` registered under `@PREFIX@/icons/scalable/actions` are
  picked up by `GtkIconTheme`, which is why `icon-name: "steam-symbolic"` just works.

If you ever change `PREFIX` or the app ID independently of each other, all three
silently stop working.

They also stop working if the app is constructed **without** an id.
`GtkApplication` derives `resource-base-path` from `application-id`, so
`Application()` leaves it `None`, the icon path is never added to the theme, and
every icon this app ships falls back to the missing-image placeholder while the
stock GTK ones keep working — which reads as "one icon is broken", not as "the
resource path is gone". `__main__.py` and `tests/smoke_window.py` both pass
`application_id=APP_ID`; anything else that builds an `Application` has to as
well.

Templates opt in explicitly via `@Gtk.Template(resource_path=f"{PREFIX}/window.ui")`.

### Game sources are auto-discovered plugins

`sources/__init__.py` walks `pkgutil.iter_modules(__path__)` and imports every
module in the package. A source module only needs three things (the
`_SourceModule` Protocol): `ID`, `NAME`, and `get_games() -> Generator[Game]`.
There is no registry to update — dropping a `.py` file into `cartridges/sources/`
is the whole registration step (`meson.build` uses `install_subdir` for that
directory, so it needs no edit either).

Each module is wrapped in a `Source`, which is itself a `Gio.ListModel[Game]`.
`get_games()` is called eagerly at startup — and again on every refresh — and may
raise `OSError` freely: the wrapper swallows it and yields an empty source (this
is the normal path for a launcher the user doesn't have installed). The established idiom is a
module-level `LOCATIONS` tuple of candidate directories plus a private
`_data_dir()` / `_config_dir()` that is one line — `return resolve(ID, LOCATIONS)`.
`sources.resolve` consults the user's override first and otherwise takes the
first candidate that exists, raising `FileNotFoundError` when neither does.
`LOCATIONS` is part of the `_SourceModule` Protocol but optional, read with
`getattr(module, "LOCATIONS", ())`, so a source with nothing to locate can omit
it.

### Re-scanning

`Source.refresh()` runs the scan again. It **only ever adds**: a game the scan
already has is updated in place with `Game.merge_scanned()` rather than
replaced, because every widget holding one also holds its action group, and a
replacement would leave them pointing at an object nothing else references.

Taking a game away is `sources.prune()`, which is deliberately **not** called
from `load()` — it is the one thing a scan does that the user cannot undo by
hand, so it only runs from `ui/games.py:refresh()`, where there is a window to
report into and an Undo on the toast. It sets the same soft `removed` flag every
other removal in the app sets; nothing is unlinked.

Two rules make pruning safe, and breaking either empties a library:

- It works from `games.stored()`, not from the model. A game uninstalled while
  the app was closed is in neither this session's scan nor its model — but it is
  in `search-provider/`'s results, which reads the same directory.
- It only believes a source that **completed** a scan (`Source.scanned`).
  Switched off, not installed, unreadable exactly this once, or simply not a
  source this build has — which is every `flatpak_` id a v2.x library holds —
  are all silence, and silence is not an answer.

`win.refresh` (Ctrl+R, and the main menu) runs it on demand. `auto-import` runs
it when the window regains focus, at most every 30 s, and keeps quiet when
nothing changed. v2.x meant "scan the launchers at startup" by that setting,
because its library was a mirror on disk that stayed put when the scan did not
run; here the sources *are* the library, so startup always scans and the setting
only decides whether it happens again while the window is open.

Both ways in go through `Window._schedule_refresh`, which puts the scan on an
idle callback rather than running it where it was asked for. Both entry points
are inside a GTK emission -- the menu item and Ctrl+R from a gesture,
`auto-import` from the `notify::is-active` that GTK emits while it is still
delivering a focus change -- and a scan reaches the whole model chain: every
property merged onto a `Game` notifies through the flatten, the `watch-items`
filter and the sort model, down to the grid. Doing that from idle keeps it out
of whatever GTK was in the middle of. `tests/smoke_window.py` asserts the
deferral.

**The deferral is not what stops the app segfaulting on a re-scan**, though
this section used to say it was. That crash -- inside GTK, no Python frame in
the backtrace, nothing in the log, some sessions and not others -- came from
the idle callback too once a core dump of it was read. Its cause is a GTK bug
and is described under "The model pipeline"; the scan only triggers it, by
setting every game's `name`.

`sources/__init__.py` also owns all platform and sandbox path resolution
(`DATA`, `CONFIG`, `CACHE`, `FLATPAK`, `APPDATA`, `APPLICATION_SUPPORT`, `OPEN`).
Under Flatpak these resolve to `HOST_XDG_*` / `/run/host` paths. Source modules
must use these constants rather than touching `GLib.get_user_data_dir()` directly.

Covers that require network access (itch, Legendary) are fetched off the main
loop via `app.create_asyncio_task(...)` and assigned to the `Game.cover` property
later; the GObject property notification updates the UI. This works because
`__main__.py` installs `GLibEventLoopPolicy`, and only because of it:
`Gio.Application.run` marks GLib's loop as the running asyncio one only when
that policy is in place, and without it `create_asyncio_task` raises. Python
3.16 removes event loop policies and PyGObject 3.58 has nothing to replace this
one with yet — its own docstring says so — so there is nothing to move to. The
first stage of `tests/smoke.sh` is what fails if the policy goes.

Nothing awaits those tasks, so `cover._fetch` catches a failed download itself.
Left alone, the failure is asyncio's to report: an `ERROR` with a traceback,
once per game, for anyone who starts the app offline.

### The model pipeline

Everything the grid shows is a chain of GTK list models, assembled at module
import time as module-level globals — there is no central controller object:

```
sources.model (ListStore[Source])
  └─ Gtk.FlattenListModel        →  every Game from every Source
       └─ Gtk.FilterListModel    →  ui/games.py: filter_ (drops removed/blacklisted)
            └─ Gtk.SortListModel →  ui/games.py: sorter (driven by the sort-mode GSetting)
```

`ui/sources.py` and `ui/collections.py` build their own filtered/sorted views over
the same underlying stores. `Window._navigate()` swaps `Window.model` between
`games.model` and a per-source model when the sidebar selection changes.
`watch_items=True` is load-bearing: it makes filters re-evaluate when a `Game`
property (e.g. `hidden`) changes, which is how the undo-toast flow works.

**Never put a filter GTK cannot watch inside a multi filter whose items are
watched.** GTK watches a filter through its `expression` property, so a filter
without one -- `CollectionFilter`, or any `Gtk.CustomFilter` -- has no watch.
`Gtk.MultiFilter` (`EveryFilter`, `AnyFilter`) stops watching an item one child
at a time, and in GTK 4.24 the loop gives up at the first child with no watch
(`gtkmultifilter.c`, `gtk_multi_filter_unwatch`: `&& child_watch` is in the
loop's condition). The children after it stay connected to the item, holding a
pointer to memory the multi filter then frees. Nothing happens until the
property they watch next changes on an item that has left the model -- and
then the app segfaults under `g_object_notify`.

Which child comes first is the iteration order of a hash table keyed by
pointer, so a given run either has the problem or does not. In one that does,
all it takes is to show another place in the sidebar, which swaps the model
under the filter and unwatches everything, and then to re-scan, which sets
every game's `name`. That is the crash that used to be blamed on scanning from
inside an emission.

So the grid's filter is two `FilterListModel`s: `CollectionFilter` on its own
in the outer one, unwatched because it announces its own changes, and the
watched `EveryFilter` in the inner one with only filters that have an
expression. `tests/smoke_window.py` checks that shape, because the crash itself
cannot be made to happen on demand.

### Actions as controllers

`Game` subclasses `Gio.SimpleActionGroup`, and `GameActions` / `CollectionActions`
are action groups instantiated *from Blueprint* and inserted into widgets with
`insert_action_group("game", ...)`. Sensitivity is not managed imperatively —
it's bound declaratively with `Gtk.PropertyExpression` / `Gtk.ClosureExpression` /
`Gtk.TryExpression` chains in the action group's `__init__`. `Gtk.TryExpression`
is used wherever the source object may be `None`.

Mutating operations (`hide`, `remove`, …) are module-level functions in
`ui/games.py` / `ui/collections.py` that flip a property and call
`Window.send_toast(..., undo=...)`. Undo is just a stored closure keyed by toast.

`GameEditable` / `CollectionEditable` are staging objects: the UI edits them, and
`apply()` commits to the real `Game` / `Collection` (creating one if absent).

### Blueprint ↔ Python

UI lives in `.blp` files compiled by `blueprint-compiler` into the `ui` GResource.
Python classes expose themselves to Blueprint via
`__gtype_name__ = __qualname__` and are referenced as `$Window`, `$GameActions`.

Blueprint has no expression language for logic, so `ui/closures.py` provides
generic closures (`if_`, `not_`, `bool_`, `all_`, `format_`, `shortcut`). Attach
them per-class with the `@closures.add(...)` decorator; in Blueprint they appear
as `$if(...)`, `$format(...)` (the trailing underscore is stripped). `$shortcut`
exists to remap `<Control>` to `<Meta>` on macOS at bind time.

A `bind` **expression** — anything with a `$closure(...)` or a property lookup in
it — is not evaluated when the template is built. It only runs once a property it
watches emits `notify`, so the target sits at its own default until then. For a
property whose *initial* value matters, that is a bug and not a visible one:
`sensitive: bind $bool(entry.text) as <bool>` leaves a row live on open and
correct only after the user has typed. The compiled `.ui` looks right and GTK
emits no warning. Drive that kind of state from Python instead — connect to
`notify::` and call the handler once in `__init__`, the way
`ui/preferences.py:_sgdb_changed` does. Plain `bind` of one property to another
is fine; it is the expression forms that wait.

### Persistence

Two separate mechanisms:

- **Collections** → GSettings key `collections` (`aa{sv}`), via
  `collections.load()` / `collections.save()`. Deletion is a soft `removed` flag
  so it can be undone; `load()` filters removed entries and immediately re-saves
  to compact them.
- **Games** → one JSON file per game in `$XDG_DATA_HOME/cartridges/games/`,
  covers in `.../covers/`. `Game.from_data()` validates against the `PROPERTIES`
  table and rejects a `version` newer than `_SPEC_READ_MAX`. **The format is
  v2.x's spec 1.5** — verified against a real 2.13.1 library, and matching
  `archive/main:cartridges/shared.py.in:40`. `save()` stamps `_SPEC_VERSION`,
  which is that same 1.5 and deliberately the *oldest* format the app can write:
  v2.13.1 drops any game numbered above its own, so writing 2.0 would make every
  game this app touches disappear from an install running beside it. The read
  ceiling stays at 2.0 because earlier builds of this app stamped that. Reading
  what the old app wrote is also why `PROPERTIES` accepts `0`/`1` for the boolean
  flags and tolerates a `null` `developer`.

Sources are authoritative for **which games exist**; disk is authoritative for
**what the user did to them**. They meet in exactly one place —
`Source._get_games`, which merges `games.stored()` onto each scanned game, stamps
`added` the first time it sees one, and saves it. Adding a merge (Phase 4's cover
override) is one line there, not a new layer.

`Game.merge_stored()` applies `added`, `hidden`, `removed`, `blacklisted` and
`last_played` — and, of the editable properties (`name`, `developer`,
`executable`), **only the ones listed in the file's `edited` key.** Every stored
file holds a `name` whether or not anyone changed it, because v2.x wrote every
property on every save, so a stored value says nothing about who chose it.
Treating each one as an edit would stop a launcher's rename ever reaching a
library that had been saved once; the list is what tells them apart.

- `Source._get_games` copies the scan's own values into `Game.launcher` **before**
  the merge lays the edits over them — the only moment they are still on the
  game. `merge_scanned` refreshes `launcher` and skips edited properties, so a
  re-scan keeps the edit and still learns what the launcher now says.
- `Game.edit()` is the only way an edit is recorded, and it records one only
  while the value differs from `launcher`. Typing the launcher's value back is
  the undo, and the restore buttons on the details page do exactly that. Compare
  with `launcher[name] or ""`: an unset developer and an empty entry are the
  same answer, and without that an Apply that changed nothing pins it.
- `save()` writes the key only when the list is non-empty, so an unedited game's
  file is what v2.x would have written. `from_data()` reads it back, or the first
  save of a game built from its file — `--launch`, `prune()` — drops it.
- A source module declaring `USER_OWNED = True` (only `imported`) gets no
  `launcher` dict, so its games never record an `edited` list: they are built
  out of these same files, and every field of them is the user's already.

v2.13.1 reads past the key but writes back only its own properties, so a game
the old app saves loses the list and with it the edits — the scan's values win
again, and nothing else is lost. Accepted: it needs both apps on one library and
the game saved by the old one, and the result is what every edit did before.

A removed imported game keeps its file, marked `removed`. That is what keeps its
id allocated, so `imported.new()` cannot hand the same one to a different game;
`imported.get_games()` skips them. `new()` reads both disk and the live
`sources.get(imported.ID)` model, because a game added earlier in the session has
no file until it is saved.

Window geometry, sort mode, and sidebar visibility live in the separate
`<APP_ID>.State` schema.

### Preferences, and why sources are not in the schema

v2.x had one boolean and one location key per source — `steam`,
`steam-location`, `lutris`, `lutris-location`. That is a hard-coded registry,
and it contradicts the `pkgutil.iter_modules` discovery above: adding a `.py`
file would suddenly need a gschema edit, a meson edit and a blueprint edit.
**Do not reintroduce per-source keys.** There are two, keyed by source id:

```xml
<key name="disabled-sources" type="as"/>
<key name="source-locations" type="a{ss}"/>
```

`Source.enabled` and `sources.location()` / `sources.set_location()` read them,
and the "Sources" group in `ui/preferences.blp` is `bind_model`ed to
`sources.model` the same way the sidebar is. Dropping a new module into
`cartridges/sources/` therefore gets it a row for free — that is the regression
test for this whole design, and `tests/test_preferences.py` runs it.

`enabled` takes effect on the *next* launch, because `sources.load()` runs once
in `do_startup`. An override that has gone missing raises rather than falling
back to guessing: the user said where the launcher lives, and silently reading
somewhere else is worse than an empty source.

### Covers

`cover.py` owns the files; `ui/cover.py` only draws them. A user's cover is
`COVERS_DIR/<id>.gif` when the image is animated and `.tiff` otherwise — v2.x's
convention, kept because the same files have to answer for the old app and for
`search-provider/`, which reads them directly. `cover.save()` writes one and
unlinks the other variant, so a game can never have two.

`cover.convert()` opens whatever the user picked: PIL first, then
`Gdk.Texture.new_from_filename` for the formats it rejects — SVG above all. It
answers `None` rather than raising, because the file came from a chooser or a
drop and picking the wrong one is a thing users do. Note that GTK 4.20+ decodes
through **glycin**, not gdk-pixbuf: without `$XDG_DATA_DIRS/glycin-loaders` and
`$XDG_DATA_DIRS/mime` that fallback fails, which is why `tests/run.sh` symlinks
both into the fixture tree.

Images are bounded to `cover.MAX_SIZE` on the way in and otherwise stored at
their native aspect ratio. The old app stretched or blurred them to fit; the
rewrite does not need to, because `ui/cover.py:_content_fit` already chooses
`COVER` or `CONTAIN` per image and `game-details.blp` renders the blurred
backdrop.

The override is applied in `Source._get_games`, so it works for **every** source,
not just manually added games. `cover.update_async()` — the network fetch itch
and Legendary use — checks `cover.exists()` first, or it would land after that
merge and quietly replace the user's choice.

`GameEditable` stages a cover rather than writing one: `stage_cover()` /
`stage_cover_removal()` set `cover` and `cover_staged`, and `apply()` is what
touches disk. The `cover_staged` flag is load-bearing — `cover` is `None` both
before the user touches it and after they remove one, and an edit that never
mentioned the cover must not write over it.

### SteamGridDB

`sgdb.py` is top level rather than under `sources/`, where `pkgutil.iter_modules`
would import it as a plugin and then fail it against the `_SourceModule`
Protocol. It is not a source: it runs *after* one, over the games a source has
already said it has.

Archived issue #411 — "some games disappear when using SteamGridDB with animated
images" — was possible in v2.x because cover art was fetched from *inside* the
import pipeline, so anything the fetch raised took the game with it. Nothing
here can make a game disappear, and that is structural rather than careful:
`sgdb.fetch()` never raises, `sgdb.update_async()` is called from
`Source._get_games` *after* the game has been yielded and saved, and the most it
ever does is write a file into `covers/`.

`wanted()` decides whether to look at all, and deviates from v2.x deliberately.
A cover already in `COVERS_DIR` is never replaced — that directory holds only
what the user set, or what this fetched earlier.

A cover the app *drew* does not count as artwork. `sources/desktop.py` and
`sources/waydroid.py` have only a launcher icon to go on, and `cover.from_icon`
puts it on a colour wash so the grid has something to show; both set
`Game.cover_is_icon`, and `wanted()` treats those games as having no cover at
all. That flag is scanned state, never stored — it says where the cover in
memory came from, and the next scan works it out again. Clear it anywhere a real
image replaces the stand-in (`Source._get_games` when a file wins, `sgdb._update`
when a fetch lands), or the game keeps claiming to be a placeholder.

`sgdb-prefer` ("Prefer Over Official Images") then decides the one case left: a
game whose *launcher* supplied real artwork. v2.x reached over covers on disk as
well, but there every cover was on disk, the launcher's included, so the setting
could not tell a user's choice from a Steam capsule. Here it can, so the setting
is read as exactly what its label says.

A key the API refuses is latched in a module-level `set` of SHA-256 digests, not
of keys: it is a credential, and a structure that might be repr'd in a traceback
is no place for one. The latch earns its keep twice — the user hears about a bad
key once rather than once per game, and a library's worth of requests is not sent
to a service that has already said no. Because it is keyed by the key, correcting
it in preferences is enough to be tried again, with no signal handler.
`sgdb.forget()` clears it, which is what `tests/fixtures.py` calls between tests.

The key itself is read only in `_key()`, goes only into an `Authorization`
header — never a query string, which is the part of a request that reaches logs
and proxies — and is read on the main loop and passed to the worker, so
GSettings is touched from one thread.

**Every outbound request has to name itself.** `cartridges.USER_AGENT` is built
from the project version and sent by `sgdb._get` *and* by `cover.image_at_url`.
steamgriddb.com and its CDN sit behind a filter that answers
`Python-urllib/<version>` — what `urlopen` sends when nothing sets one — with
**403, before the API is consulted**. So the failure is not a bad key and not an
unknown game: it is every call, for everyone, forbidden, and `fetch()` swallows
it like any other error. `tests/test_sgdb.py` asserts the header because a local
server answers whatever it is sent, so no suite can observe this — it was found
with a real key against the real host.

`errors.queue()` now delivers to a listener as well as to `do_activate`'s drain.
`Window.__init__` registers `send_error` and unregisters it on `destroy`.
Without that, anything raised after startup — a refresh the user asked for, a
cover fetch coming back a minute in — was queued for a drain that had already
happened, and never shown.

### The search provider

`search-provider/` is a separate program, installed to `libexecdir` and started
by the session bus when GNOME Shell wants results. It **must not import the
app**: the Shell activates it while the user is typing, so it has to start in
milliseconds, and it reads `GAMES_DIR/*.json` and `COVERS_DIR/<id>.{tiff,gif}`
itself rather than through `cartridges`. It never touches GTK — `GdkPixbuf` is
enough to turn a cover into the Shell's `icon-data` variant.

It reloads the library on every method call. That looks wasteful and is not:
the service exits after ten idle seconds, so the re-read only ever repeats
within one burst of typing, and it is what makes a game added while the Shell
is open findable without restarting anything.

The `.ini` it installs names `ObjectPath=@PREFIX@/SearchProvider`, so it is one
more thing that breaks silently if `PREFIX` and the app ID ever stop agreeing.

Picking a result spawns the app again rather than talking to it:

- `--launch <id>` is answered in `Application.do_handle_local_options`, which
  runs **before** registration and startup. That is deliberate — going through
  the primary instance would mean scanning every launcher on disk to run one
  command. It reads the stored JSON, builds a `Game`, plays it and exits.
- `--search <terms>` needs the window, so it goes the other way: the app sets
  `HANDLES_COMMAND_LINE` and answers in `do_command_line`, which runs in the
  *running* instance when there is one. It drives `Window.search_entry` rather
  than `Window.search_text`, so what the filter matches and what the user can
  see agree.

`Application.__init__` ORs `HANDLES_COMMAND_LINE` into `props.flags` instead of
passing `flags=` to `super()`, because `tests/smoke_window.py` constructs the
app with `NON_UNIQUE` of its own.

### Gamepad support

`gamepads.py` is Linux-only (Manette). `__init__.py` still guards its
`gi.require_version` with `sys.platform.startswith("linux")`, but the module
itself is **no longer guarded at every import site**: `ui/window.py` and
`ui/game_details.py` import `GamepadNavigable` from it at the top level, and it
imports `Manette` at module level in turn. Importing the app on a non-Linux
platform would now fail. That is accepted — this fork is Linux/Flatpak only —
but it is why the `win32`/`darwin` branches elsewhere in the tree are dead code
rather than a supported path.

Controller input is forwarded to whatever holds focus: a widget opts in by
mixing in `GamepadNavigable` and overriding the methods it cares about. Under
that, it reimplements grid/sidebar focus navigation by hand on top of
`child_focus()` and `keynav_failed()`, and is the most fragile part of the
codebase. `Gamepad.press()` is the one way in, for a real button and for
`tests/gamepad_window.py` alike.

| Button (Xbox / evdev) | Method | On the main page |
| --- | --- | --- |
| A / 304 | `activate_button_pressed()` | what clicking the cover does |
| B / 305 | `return_button_pressed()` | close what is open, else back |
| Y / 307 | `filter_button_pressed()` | the Sort & Filter menu |
| X / 308 | `secondary_button_pressed()` | what the cover does *not* do |
| LB, RB / 310, 311 | `switch_button_pressed(step)` | previous / next sidebar place |
| Back / 314 | `menu_button_pressed()` | the main menu |
| Start / 315 | `options_button_pressed()` | the focused game's menu |

**A controller is ignored while the window is in the background.** Manette
reads the device, not the window, so nothing else stops a button meant for the
game being played from launching another one — which is exactly what happened
before `Gamepad._navigable()` checked `is-active`.

The options button opens the focused game's menu through
`GameItem.toggle_options()`, and Menu and Shift+F10 reach the same thing from
the keyboard through `win.game-options`. Three things there are each
load-bearing, and `tests/gamepad_window.py` fails without any one of them:

- **The focus has to be put into the popover by hand**, which is what
  `gamepads.toggle_menu()` is for. One opened with no pointer and no key press
  is left without it — on a real, active window too — so every direction walks
  the grid behind an open menu. `gamepads.activate()` routes a menu button
  through it, so the same holds for the main menu and the sort menu.
- **A menu opened by its own button puts the focus back where it found it.**
  Back and Y open the two menus in the header bar from wherever the focus is,
  and left alone GTK hands it to the menu's button when the menu closes -- up
  in the header bar, where the next direction starts from. `Window` remembers
  the widget in `_menu_return` and restores it, unless the focus has already
  gone somewhere of its own accord: an entry can open a dialog. A menu reached
  by moving to its button and activating it is left to close as GTK has it.
- **`move_focus()` asks `Window.move_popover_focus()` first.** `child_focus()`
  on the page happens to move through an open menu too, but it cannot wrap, and
  the "up from the first row goes to the search entry" rule fires from inside
  the menu, because a menu entry also has the grid for an ancestor.
- **The focus goes back to the grid's child before `CollectionsBox.finish()`
  runs**, not after. `finish()` removes the collection buttons, and when one of
  them had the focus GTK moves it to the next thing in tab order: the next game.

A popover's parent chain runs through the widget it is attached to, so
`get_gamepad_navigable_ancestor()` finds the page from inside one, and a menu
needs no mixin of its own. **Dialogs are in the window too**: an `Adw.Dialog`
presented on an `Adw.ApplicationWindow` is a child of it, not a root of its
own, so the focus inside one still leads to `Window`. `Window.move_focus()`
hands every direction to the dialog while one is open — the rules below that
point are about the page, and would send the focus there from under it — and
the return button closes it. Text still needs a keyboard: nothing here types.

With the focus on nothing — which closing a dialog or emptying the grid can
leave — `Gamepad` falls back to the window, and the window puts it on the grid.
Before that, no button did anything from then on.

`Window.gamepad_active` is whether a controller is what the window was last
worked with: `Gamepad` sets it, a key or the pointer clears it, and the prompt
bar at the bottom of the window is revealed by it. What the prompts say is
worked out from where the focus is, in `Window._get_prompts()`, and redone
whenever the focus moves — every change of context a controller can make moves
it. They name the buttons as an Xbox controller prints them, whatever is
plugged in.

## Conventions

- Every file starts with an SPDX identifier (`GPL-3.0-or-later`) and
  `SPDX-FileCopyrightText` lines. Preserve existing ones and append your own.
- Ruff runs with `select = ["ALL"]`; Pyright is `strict`. Docstrings are required
  on public functions/classes (`D1xx` is mostly enabled) — match the existing
  terse imperative style.
- Prefer `obj.props.foo` over `obj.get_foo()`.
- Use `from gettext import gettext as _` for translatable strings (`_` is
  declared as a Ruff builtin).
- When adding files, update the corresponding lists — they are not globbed:
  - a `.py` file under `cartridges/` or `cartridges/ui/` → `python.install_sources(...)`
    in that directory's `meson.build` (`sources/` is exempt, it uses `install_subdir`)
  - a `.blp` file → the `blueprints` custom_target `input` list **and** its
    `output` list (which names every generated `.ui`) **and**
    `ui/ui.gresource.xml.in`
  - an icon → `data/icons/icons.gresource.xml.in`
  - anything with translatable strings (`.py` or `.blp`) → `po/POTFILES.in`
    (kept sorted; enforced by pre-commit)

## Known gaps

Verified missing or unwired — check before assuming a feature works:

- SteamGridDB fills gaps only: it never replaces a cover the user set, and
  replaces a launcher's own artwork only when "Prefer Over Official Images" is
  on. There is no "update covers" button — `win.refresh` (Ctrl+R) re-runs the
  scan, which re-runs the lookup for whatever still has no art.
- `Gtk.FileDialog` goes through the XDG desktop portal, so the "Set Cover" picker
  cannot be driven from a headless display — `tests/smoke.sh` covers the staged
  preview instead, and the picker itself is checked by hand.
- Removing a cover from a *scanned* game clears the artwork its launcher
  supplied too, until the next startup re-reads it.
- Translations are the archive's, merged onto the rewrite's strings: 38
  languages, most around 88 of 141 messages with ~23 fuzzy. The rewrite changed
  enough wording that a lot went fuzzy or obsolete, which is expected — the
  obsolete entries are kept as `#~` so a translator can recover them. `ia` was
  already an empty stub upstream. `po/cartridges.pot` is generated, not
  committed: regenerate with `ninja -C _build cartridges-pot`, and merge it into
  the catalogues with `ninja -C _build cartridges-update-po`.
- "Reset Cartridges" in preferences deletes `~/.local/share/cartridges`, which
  is **not** keyed by app id: the development build and a release build share
  one library, deliberately, because it is the one v2.x wrote. Resetting from a
  development build takes the real library with it. The typed confirmation is
  the only thing standing in front of that.
- There is no Flatpak source, deliberately. `sources/desktop.py` already walks
  `XDG_DATA_DIRS`, which is where flatpak exports its `.desktop` files, and
  filters on `Categories=Game` — the same test v2.x's Flatpak source used. The
  consequence is that a v2.x `flatpak_<app-id>` game comes back as
  `desktop_<app-id>`, so any hiding or blacklisting done to it in the old app
  is not carried over.
- Also absent vs. `archive/main`: Windows/macOS packaging (`build-aux/`). The
  code still has `win32`/`darwin` branches, but there is no build path for
  those platforms.
- A controller cannot type. It reaches every row of a dialog and can flip,
  pick and close, but an entry — a collection's name, the SteamGridDB key, a
  game's details in edit mode — needs a keyboard.
- The button prompts say A, B, X and Y whatever is plugged in, and the button
  codes in `gamepads.py` are fixed: there is no remapping, and a controller
  that prints other letters on those buttons is not told so.
- Whether plugging a controller in while the app is running is noticed inside
  the Flatpak has not been checked. From the development box it is not: udev's
  events do not reach a process in a rootless container, so start the app
  after the controller. That is the container, not the app.
- An edit to a scanned game is lost if v2.x saves that game afterwards: it
  drops the `edited` key it does not know — see "Persistence".

One thing the archived tracker lists that turned out **not** to apply here:

- #243, "library scrolls to the top when you hide a game", does not reproduce.
  With `watch_items=True` the filter re-evaluates in place and the
  `ScrolledWindow`'s adjustment does not move — checked at 120 games with the
  hidden one above, at, and below the viewport.
