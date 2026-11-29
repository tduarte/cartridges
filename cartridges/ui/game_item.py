# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 kramo
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

from typing import Any

from gi.repository import Gio, GObject, Gtk

from cartridges import SETTINGS
from cartridges.config import PREFIX
from cartridges.games import Game

from . import closures
from .collections import CollectionActions, CollectionsBox
from .cover import Cover  # noqa: F401
from .games import GameActions


@Gtk.Template(resource_path=f"{PREFIX}/game-item.ui")
@closures.add(closures.if_)
class GameItem(Gtk.Box):
    """A game in the grid."""

    __gtype_name__ = __qualname__

    motion: Gtk.EventControllerMotion = Gtk.Template.Child()
    options: Gtk.MenuButton = Gtk.Template.Child()
    collections_box: CollectionsBox = Gtk.Template.Child()
    play: Gtk.Button = Gtk.Template.Child()

    game_actions: GameActions = Gtk.Template.Child()
    collection_actions: CollectionActions = Gtk.Template.Child()

    game = GObject.Property(type=Game)
    position = GObject.Property(type=int)

    # The setting, as something Blueprint can bind. `Gio.Settings.bind` drops
    # itself when the object is finalized, which a plain `changed::` handler
    # would not -- and the grid makes and discards these by the dozen.
    cover_launches_game = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

        SETTINGS.bind(
            "cover-launches-game",
            self,
            "cover-launches-game",
            Gio.SettingsBindFlags.GET,
        )

        self.insert_action_group("game", self.game_actions)
        self.insert_action_group("collection", self.collection_actions)
        self._reveal_buttons()

    @Gtk.Template.Callback()
    def _reveal_buttons(self, *_args):
        for widget, reveal in (
            (self.play, contains_pointer := self.motion.props.contains_pointer),
            (self.options, contains_pointer or self.options.props.active),
        ):
            widget.props.can_focus = widget.props.can_target = reveal
            (widget.remove_css_class if reveal else widget.add_css_class)("hidden")

    def toggle_options(self):
        """Open the options menu and put the focus in it, or close it again.

        For input that has no pointer to hover with. The button itself stays
        out of the focus chain -- `_reveal_buttons` only lets it in while the
        pointer is over the item -- so this is the one way a controller gets
        to the menu, and the menu being open is what reveals the button.
        """
        if self.options.props.active:
            self.options.popdown()
            return

        self.options.popup()

        # A popover opened without a pointer or a key press is left without
        # the focus, which stays on the item underneath: every direction then
        # moves through the grid behind an open menu, and nothing reaches it.
        popover = self.options.props.popover
        if popover and not popover.get_focus_child():
            popover.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _return_focus(self):
        # Closing the menu can leave the focus on the button that opened it,
        # which `_reveal_buttons` is about to hide and take out of the focus
        # chain -- or on nothing at all. Either way the next direction pressed
        # has nowhere to start from, so hand the focus back to the grid's own
        # child. Not when it has already gone somewhere else: "Edit" closes
        # this menu on its way to another page.
        if not (root := self.props.root) or not (row := self.props.parent):
            return

        # `get_focus()`, not `props`: `focus-widget` belongs to `Gtk.Window`,
        # and a root is only promised to be a `Gtk.Root`.
        focus = root.get_focus()
        if not focus or focus.is_ancestor(self):
            row.grab_focus()

    @Gtk.Template.Callback()
    def _setup_collections(self, button: Gtk.MenuButton, *_args):
        if button.props.active:
            self.collections_box.build()
            return

        # Before the box is emptied, not after. `finish()` removes the buttons,
        # and when the focus was on one of them GTK moves it to the next thing
        # in tab order -- which is the game after this one.
        self._return_focus()
        self.collections_box.finish()
