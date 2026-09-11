# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Test suite for Cartridges.

Run it with `tests/run.sh`, never with a bare `python -m unittest`: the app is
only importable from an installed prefix, and the suite must run against
throwaway XDG directories and an in-memory GSettings backend.
"""
