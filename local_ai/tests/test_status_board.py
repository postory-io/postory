"""The status board alone: a check slower than its deadline keeps the last known state."""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge.common import BridgeError  # noqa: E402
from bridge.status import Board  # noqa: E402


class SlowCheckTest(unittest.TestCase):
    def setUp(self):
        self.slow = False

        def check(call):
            if self.slow:
                raise BridgeError("failed", "The request did not finish within 15 s.")
            return "ready", None, None

        settings = types.SimpleNamespace(status_ttl=0)
        self.board = Board(settings, {"grok": check})

    def test_a_slow_check_keeps_the_last_known_state(self):
        self.assertEqual(self.board.all(["grok"])["providers"]["grok"]["state"], "ready")
        self.slow = True
        time.sleep(0.01)
        self.assertEqual(self.board.all(["grok"])["providers"]["grok"]["state"], "ready")

    def test_a_slow_check_after_a_noted_limit_reads_limited(self):
        self.slow = True
        self.board.note_limited("grok")
        row = self.board.all(["grok"])["providers"]["grok"]
        self.assertEqual(row["state"], "limited")
        self.assertIsNotNone(row["resets_at"])

    def test_a_slow_check_with_nothing_known_reads_unavailable(self):
        self.slow = True
        self.assertEqual(self.board.all(["grok"])["providers"]["grok"]["state"], "unavailable")


if __name__ == "__main__":
    unittest.main()
