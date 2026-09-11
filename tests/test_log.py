# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""Logging setup.

Unattended runs are debugged from the log file or not at all, so the one thing
worth asserting is that it is really written.
"""

import logging
import unittest

from tests import fixtures


class TestSetup(fixtures.FixtureTestCase):
    """`log.setup()` produces a readable session file."""

    def setUp(self):
        """Restore the root logger afterwards, so other tests keep working."""
        super().setUp()

        root = logging.getLogger()
        handlers, level = root.handlers.copy(), root.level
        self.addCleanup(setattr, root, "level", level)
        self.addCleanup(setattr, root, "handlers", handlers)

    def test_writes_a_log_file(self):
        """The file lands in the cache directory and has content in it."""
        from cartridges import log

        log.setup()
        logging.getLogger("cartridges.test").warning("hello from the test suite")
        logging.shutdown()

        self.assertTrue(log.LOG_FILE.is_file())
        self.assertIn("hello from the test suite", log.LOG_FILE.read_text("utf-8"))

    def test_rotates_per_session(self):
        """Two runs leave the older session beside the current one."""
        from cartridges import log

        log.setup()
        logging.getLogger("cartridges.test").warning("first session")
        logging.shutdown()

        log.setup()
        logging.getLogger("cartridges.test").warning("second session")
        logging.shutdown()

        self.assertIn("second session", log.LOG_FILE.read_text("utf-8"))
        self.assertIn(
            "first session",
            log.LOG_FILE.with_suffix(".log.1").read_text("utf-8"),
        )

    def test_debug_info_names_the_log_file(self):
        """It is what a user pastes into a bug report."""
        from cartridges import log

        self.assertIn(str(log.LOG_FILE), log.debug_info())


if __name__ == "__main__":
    unittest.main()
