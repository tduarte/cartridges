# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 kramo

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

    @Gtk.Template.Callback()
    def _setup_collections(self, button: Gtk.MenuButton, *_args):
        if button.props.active:
            self.collections_box.build()
        else:
            self.collections_box.finish()
