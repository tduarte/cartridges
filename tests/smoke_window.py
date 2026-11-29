# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Build the real `Window` once, through the real `Application`, then quit.

`--gapplication-service` runs `do_startup` but never `do_activate`, so it proves
nothing about the UI: a Blueprint that no longer matches its `Gtk.Template.Child`
declarations fails only when the template is instantiated. This runs that step
and nothing else -- the window is built and destroyed without being presented,
so the check needs a display but never flashes one up.

Run it through `tests/smoke.sh`, which supplies the isolated environment.
"""

import sys
import traceback
from typing import TYPE_CHECKING, cast

import gi

# `cartridges/__init__.py` pins these too, but import sorting puts it after
# `gi.repository`, and by then GI has already picked a version and warned.
gi.require_versions({"Gtk": "4.0", "Adw": "1"})

from gi.events import GLibEventLoopPolicy
from gi.repository import Adw, Gio, GLib, GObject, Gtk
from PIL import Image

from cartridges import SETTINGS, cover, sources
from cartridges.application import Application
from cartridges.config import APP_ID
from cartridges.games import Game
from cartridges.sources import imported
from cartridges.ui import games
from cartridges.ui.cover import Cover
from cartridges.ui.game_item import GameItem
from cartridges.ui.preferences import Preferences
from cartridges.ui.sources import SourceSidebarItem
from cartridges.ui.window import Window

if TYPE_CHECKING:
    from collections.abc import Iterable

# The game `tests/smoke.sh` seeds before running this.
SEEDED = "imported_0"

_failures: list[BaseException] = []


def _probe(app: Application):
    # `do_activate` would present a window and keep the app alive; this replaces
    # it, so the emission has to stop before the default handler runs.
    app.stop_emission_by_name("activate")

    try:
        window = Window(application=app)
        if window.props.application is not app:
            msg = "window was not attached to the application"
            raise RuntimeError(msg)

        _check_library()
        _check_game_item()
        _check_cover_preview(window)
        _check_restore_buttons(window)
        _check_progress_bar(window)
        _check_refresh_is_deferred(window)
        _check_watched_filters(window)
        _check_preferences(app)
        window.destroy()
    except Exception as error:  # noqa: BLE001
        _failures.append(error)
        traceback.print_exc()

    app.quit()


def _check_library():
    """Check the seeded game survived startup and the sidebar shows it."""
    source = sources.get(imported.ID)

    if SEEDED not in (idents := [game.game_id for game in source]):
        msg = f"{SEEDED} did not come back from the imported source: {idents}"
        raise RuntimeError(msg)

    # `SourceSidebarItem` binds its visibility to its filtered model's
    # `n-items`, which is why "Added" was invisible for everyone until games
    # were actually stored: there was never anything for it to hold.
    if not SourceSidebarItem(source).props.visible:
        msg = "the Added sidebar item is hidden with a game in the source"
        raise RuntimeError(msg)


def _check_game_item():
    """Check the grid item's button takes whichever job the cover does not.

    `cover-launches-game` is two `$if` bindings on a template nothing else
    here instantiates: the grid is never presented, so the seeded library on
    its own proves nothing about them. A binding with no explicit type
    compiles fine and then fails to build the item at all.
    """
    item = GameItem(game=_seeded())
    seen: dict[bool, tuple[str, str]] = {}

    for launches in (False, True):
        SETTINGS.set_boolean("cover-launches-game", launches)
        seen[launches] = (
            item.play.props.action_name or "",
            item.play.props.label or "",
        )

    expected = {False: "game.play", True: "game.details"}

    for launches, (action, label) in seen.items():
        if action != expected[launches]:
            msg = f"with cover-launches-game {launches} the button ran {action!r}"
            raise RuntimeError(msg)
        if not label:
            msg = f"the button lost its label with cover-launches-game {launches}"
            raise RuntimeError(msg)

    if seen[False][1] == seen[True][1]:
        msg = f"the button reads {seen[False][1]!r} either way"
        raise RuntimeError(msg)

    SETTINGS.reset("cover-launches-game")


def _check_preferences(app: Application):
    """Check the preferences dialog builds and lists every discovered source.

    One row per source with no registry to keep in step is the whole point of
    keying the settings by source id, and `bind_model` is the only thing making
    it true -- neither the Blueprint nor the gschema names a single source.
    """
    if not app.lookup_action("preferences"):
        msg = "the menu item has no action behind it"
        raise RuntimeError(msg)

    dialog = Preferences()
    rows = _rows(dialog.sources_group)
    titles = sorted(row.props.title for row in rows)
    expected = sorted(source.name for source in sources.model)

    if titles != expected:
        msg = f"sources listed {titles}, model has {expected}"
        raise RuntimeError(msg)

    # A source that declares `LOCATIONS` gets somewhere to put a path; one that
    # reads from everywhere at once gets a plain switch.
    located = {row.props.title for row in rows if isinstance(row, Adw.ExpanderRow)}
    if not located:
        msg = "no source offered a location to override"
        raise RuntimeError(msg)

    _check_sgdb_rows(dialog)
    _check_reset_confirmation(dialog)
    dialog.force_close()


def _check_sgdb_rows(preferences: Preferences):
    """Check the row the user types their SteamGridDB key into.

    Two things that are easy to get wrong and invisible afterwards: the key is
    a credential, so its row has to be the masked one rather than a plain
    `Adw.EntryRow`; and the switches have to be dead until there is a key
    behind them, because `sgdb.enabled()` reads a switch with no key as off
    and a switch that claims to be on while doing nothing is worse than one
    that is visibly unavailable.
    """
    # By GType rather than `isinstance`: the annotation on the child is a
    # declaration, so the type checker already believes it. What is being
    # checked here is what the Blueprint actually built.
    built = preferences.sgdb_key_row.__gtype__.name

    if built != "AdwPasswordEntryRow":
        msg = f"the API key row is an {built}, not the masked one"
        raise RuntimeError(msg)

    switches = (
        preferences.sgdb_row,
        preferences.sgdb_prefer_row,
        preferences.sgdb_animated_row,
    )

    SETTINGS.reset("sgdb-key")
    SETTINGS.reset("sgdb")

    if any(row.props.sensitive for row in switches):
        msg = "a SteamGridDB switch was live with no key behind it"
        raise RuntimeError(msg)

    # Not a real key, and the settings backend is `memory` here in any case.
    preferences.sgdb_key_row.props.text = "smoke-test-key"

    if SETTINGS.get_string("sgdb-key") != "smoke-test-key":
        msg = "typing in the key row did not reach the setting"
        raise RuntimeError(msg)

    if not preferences.sgdb_row.props.sensitive:
        msg = "a key was entered and the switch stayed dead"
        raise RuntimeError(msg)

    # The other two say what to do about art the app would otherwise have, so
    # they mean nothing until the feature itself is switched on.
    if preferences.sgdb_prefer_row.props.sensitive:
        msg = "the prefer switch was live with the feature off"
        raise RuntimeError(msg)

    preferences.sgdb_row.props.active = True

    if not all(row.props.sensitive for row in switches):
        msg = "the feature was switched on and a switch stayed dead"
        raise RuntimeError(msg)

    SETTINGS.reset("sgdb-key")
    SETTINGS.reset("sgdb")


def _check_reset_confirmation(preferences: Preferences):
    """Check the one thing in this app that cannot be undone stays shut.

    `reset()` deletes the real library -- `DATA_DIR` is not keyed by app id, so
    a development build resets the release build's too. The typed word is the
    only thing in front of it, and a confirmation whose button is live before
    anything is typed is no confirmation at all.
    """
    dialog = preferences.reset_dialog()

    entry = next(
        widget
        for widget in _rows(cast(Adw.PreferencesGroup, dialog.props.extra_child))
        if isinstance(widget, Adw.EntryRow)
    )

    for typed, enabled in (("", False), ("cartridges", False), ("Cartridges", True)):
        entry.props.text = typed
        if dialog.get_response_enabled("reset") is not enabled:
            msg = f"typing {typed!r} left Reset {'enabled' if enabled else 'disabled'}"
            raise RuntimeError(msg)

    if dialog.props.default_response != "cancel":
        msg = "Return in the confirmation would reset the library"
        raise RuntimeError(msg)

    dialog.force_close()


def _rows(group: Adw.PreferencesGroup) -> list[Adw.PreferencesRow]:
    """Collect the group's own rows, not the ones nested inside an expander."""
    found: list[Adw.PreferencesRow] = []
    stack: list[Gtk.Widget] = [group]

    while stack:
        child = stack.pop().get_first_child()
        while child:
            if isinstance(child, Adw.PreferencesRow):
                found.append(child)
            else:
                stack.append(child)
            child = child.get_next_sibling()

    return found


def _check_progress_bar(window: Window):
    """Check the bar that says covers are being fetched.

    Hidden at rest and shown by the count in `cover.py`, which is a plain
    property binding rather than a Blueprint expression -- so unlike an
    expression it has to be live the moment the window is built, and this is
    the only gate that builds one.
    """
    bar = window.progress_bar
    built = bar.__gtype__.name

    if built != "GtkProgressBar":
        msg = f"the progress bar is a {built}"
        raise RuntimeError(msg)

    # `osd` is what makes it the thin line under the header bar rather than a
    # full-height bar sitting on top of the first row of games.
    if not bar.has_css_class("osd"):
        msg = "the progress bar is not styled as an overlay"
        raise RuntimeError(msg)

    if bar.props.visible:
        msg = "the progress bar was visible with nothing downloading"
        raise RuntimeError(msg)

    cover.downloads.started()
    cover.downloads.started()
    cover.downloads.finished()

    if not bar.props.visible:
        msg = "the progress bar stayed hidden while covers were downloading"
        raise RuntimeError(msg)

    if bar.props.fraction != 0.5:  # noqa: PLR2004
        msg = f"the progress bar read {bar.props.fraction}, not half"
        raise RuntimeError(msg)

    cover.downloads.finished()

    if bar.props.visible:
        msg = "the progress bar stayed up after the last cover landed"
        raise RuntimeError(msg)


def _check_refresh_is_deferred(window: Window):
    """Check that asking for a scan does not run one then and there.

    Both ways in arrive from inside a GTK dispatch -- the menu item and Ctrl+R
    from a gesture, `auto-import` from the `notify::is-active` GTK emits while
    it is still delivering a focus change -- and a scan reaches the whole model
    chain down to the grid, so it waits for idle. Checkable only here: the
    action needs a real window.
    """
    scans: list[bool] = []
    original = games.refresh

    def record(*, quiet: bool = False):
        scans.append(quiet)

    games.refresh = record

    try:
        window.activate_action("win.refresh")

        if scans:
            msg = "the scan ran inside the dispatch that asked for one"
            raise RuntimeError(msg)

        context = GLib.MainContext.default()

        while context.pending():
            context.iteration(False)

        if scans != [False]:
            msg = f"the deferred scan did not run: {scans}"
            raise RuntimeError(msg)
    finally:
        games.refresh = original


def _check_watched_filters(window: Window):
    """Check nothing GTK cannot watch sits in a multi filter of watched items.

    `Gtk.MultiFilter` stops watching an item one child at a time, and gives up
    at the first child that had no watch -- which is any filter with no
    `expression` property, such as one written here. The children after it
    stay connected to the item with a pointer to memory that has just been
    freed, and the next time the property they watch changes, the app
    segfaults inside GTK with no Python frame anywhere near. Which child comes
    first is a hash table's business, so it happens in some runs and not in
    others, and only once a game has left a model and then been renamed.

    So the shape is what is checked: nothing else about this is repeatable.
    """
    model = cast("GObject.Object | None", window.grid.props.model)

    while model:
        if isinstance(model, Gtk.FilterListModel) and model.props.watch_items:
            top = model.props.filter
            pending: list[Gtk.Filter | None] = [top]

            while pending:
                if not (filter_ := pending.pop()):
                    continue

                if isinstance(filter_, Gtk.MultiFilter):
                    pending += cast("Iterable[Gtk.Filter]", filter_)
                elif filter_ is not top and not hasattr(filter_.props, "expression"):
                    msg = f"{type(filter_).__name__} is in a watched multi filter"
                    raise RuntimeError(msg)

        model = cast(
            "GObject.Object | None",
            model.get_property("model") if hasattr(model.props, "model") else None,
        )


def _check_cover_preview(window: Window):
    """Check the details page's cover follows what the user stages.

    The three branches of one Blueprint binding, which GtkBuilder only ever
    evaluates on a live template -- an untyped fallback in it compiles fine and
    then fails to build the whole page.
    """
    details = window.details
    details.game = _seeded()
    editable = details.game_editable
    preview = cast(Cover, details.cover_overlay.get_child())

    stored = preview.paintable
    if stored is None:
        msg = "the seeded cover never reached the details page"
        raise RuntimeError(msg)

    details.edit()

    with Image.new("RGB", (200, 300), "crimson") as image:
        editable.stage_cover(image)

        if preview.paintable is not editable.cover:
            msg = "a staged cover is not what the details page shows"
            raise RuntimeError(msg)

        editable.stage_cover_removal()

        # Not the stored cover: staging a removal has to read as "no cover",
        # and falling through to the game's own would show the very file the
        # user just asked to delete.
        if preview.paintable is not None:
            msg = "removing a cover left one on screen"
            raise RuntimeError(msg)

        editable.reset()

        if preview.paintable is not stored:
            msg = "cancelling an edit did not bring the stored cover back"
            raise RuntimeError(msg)


def _check_restore_buttons(window: Window):
    """Check each field offers the launcher's value back only when it differs.

    Visibility is set from Python on `notify::text`, so this is also the check
    that the three buttons and both newly declared entries exist in the
    Blueprint -- a missing `Gtk.Template.Child` is `None` here, not an error.
    """
    details = window.details
    game = Game(game_id="steam_620", source="steam", name="Portal 2", executable="true")
    game.launcher = {"name": "portal-2", "developer": None, "executable": "true"}

    details.game = game
    details.edit()

    shown = {
        name: getattr(details, f"{name}_restore").props.visible
        for name in ("name", "developer", "executable")
    }
    if shown != {"name": True, "developer": False, "executable": False}:
        msg = f"restore buttons do not match the edited fields: {shown}"
        raise RuntimeError(msg)

    details.name_restore.emit("clicked")

    if details.name_entry.props.text != "portal-2":
        msg = "restoring the title did not put the launcher's back"
        raise RuntimeError(msg)

    if details.name_restore.props.visible:
        msg = "the restore button stayed after there was nothing to restore"
        raise RuntimeError(msg)

    # A manually added game has no launcher to go back to.
    details.game = _seeded()

    if any(
        getattr(details, f"{name}_restore").props.visible
        for name in ("name", "developer", "executable")
    ):
        msg = "a manually added game offers to restore a launcher's value"
        raise RuntimeError(msg)

    details.editing = False


def _seeded() -> Game:
    return next(game for game in sources.get(imported.ID) if game.game_id == SEEDED)


def main() -> int:
    """Run the application far enough to build its window."""
    app = Application(
        application_id=APP_ID,
        # Otherwise a Cartridges already running on this display answers for us.
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    app.connect("activate", _probe)

    with GLibEventLoopPolicy():
        status = app.run([])

    if _failures:
        return 1
    return status


if __name__ == "__main__":
    sys.exit(main())
