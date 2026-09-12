# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2025 Zoey Ahmed
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel

import gettext
import importlib.resources
import locale
import signal
import sys
from pathlib import Path

import gi

gi.require_versions({
    "Gdk": "4.0",
    "Gtk": "4.0",
    "Adw": "1",
})

if sys.platform.startswith("linux"):
    gi.require_version("Manette", "0.2")


from gi.repository import Gio, GLib

from .config import APP_ID, LOCALEDIR, VERSION

DATA_DIR = Path(GLib.get_user_data_dir(), "cartridges")

# Sent on every request this app makes. Not decoration: steamgriddb.com sits
# behind a filter that answers `Python-urllib/<version>` with 403 and never
# reaches the API, so a request with no user agent of its own does not fail as
# a bad key or a missing game -- it fails as forbidden, everywhere, always.
# Named so an operator seeing it in a log can tell who is calling.
USER_AGENT = f"Cartridges/{VERSION} (+https://github.com/tduarte/cartridges)"
SETTINGS = Gio.Settings(schema_id=APP_ID)
STATE_SETTINGS = Gio.Settings(schema_id=f"{APP_ID}.State")

signal.signal(signal.SIGINT, signal.SIG_DFL)

if sys.platform.startswith("linux"):
    locale.bindtextdomain("cartridges", LOCALEDIR)
    locale.textdomain("cartridges")

gettext.bindtextdomain("cartridges", LOCALEDIR)
gettext.textdomain("cartridges")

for file in importlib.resources.files("cartridges.resources").iterdir():
    with importlib.resources.as_file(file) as path:
        resource = Gio.Resource.load(str(path))
        Gio.resources_register(resource)
