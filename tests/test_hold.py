import asyncio
import json
import logging
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import solar_charger as sc
except ImportError:  # a Mac that only shows the menu doesn't have the service's libraries
    sc = None

OK_MODE = {"set_operation": {"result": "Operation mode updated"}}
OK_GRID = {"response": ""}
FAILED = {"error": "Max retries exceeded"}
NOT_FOUND = {"set_operation": {"real_mode": "backup", "result": "BatteryNotFound"}}


class FakePowerwall:
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def answer(self, what):
        self.sent.append(what)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    def set_mode(self, mode):
        return self.answer(mode)

    def set_grid_charging(self, on):
        return self.answer(on)


@unittest.skipIf(sc is None, "service libraries not installed")
class HoldTest(unittest.TestCase):
    def setUp(self):
        self.old = sc.PW_HOLD_FILE
        self.tmp = tempfile.TemporaryDirectory()
        sc.PW_HOLD_FILE = os.path.join(self.tmp.name, "hold.json")
        logging.disable(logging.CRITICAL)

    def tearDown(self):
        sc.PW_HOLD_FILE = self.old
        self.tmp.cleanup()
        logging.disable(logging.NOTSET)

    def run_hold(self, pw, *wants):
        c = sc.Charger.__new__(sc.Charger)
        c.pw, c.dry, c.cfg = pw, False, {}
        for want in wants:
            asyncio.run(c.hold_powerwalls(want))

    def test_hold_is_sent_once_when_accepted(self):
        pw = FakePowerwall(OK_MODE, OK_GRID)
        self.run_hold(pw, True, True)
        self.assertEqual(pw.sent, ["backup", False])
        self.assertTrue(sc.holding())

    def test_failed_hold_is_sent_again(self):
        for bad in (FAILED, NOT_FOUND, None, OSError("offline")):
            pw = FakePowerwall(bad, OK_GRID, OK_MODE, OK_GRID)
            self.run_hold(pw, True)
            self.assertFalse(sc.holding())
            self.run_hold(pw, True)
            self.assertTrue(sc.holding())
            os.remove(sc.PW_HOLD_FILE)

    def test_half_a_hold_is_still_released(self):
        pw = FakePowerwall(OK_MODE, FAILED, OK_MODE, OK_GRID)
        self.run_hold(pw, True, False)
        self.assertEqual(pw.sent[2:], ["self_consumption", True])
        self.assertFalse(os.path.exists(sc.PW_HOLD_FILE))

    def test_failed_release_is_sent_again(self):
        pw = FakePowerwall(OK_MODE, OK_GRID, FAILED, FAILED, OK_MODE, OK_GRID)
        self.run_hold(pw, True, False)
        self.assertTrue(os.path.exists(sc.PW_HOLD_FILE))
        self.run_hold(pw, False)
        self.assertFalse(os.path.exists(sc.PW_HOLD_FILE))

    def test_hold_is_sent_again_after_a_failed_release(self):
        pw = FakePowerwall(OK_MODE, OK_GRID, OK_MODE, FAILED, OK_MODE, OK_GRID)
        self.run_hold(pw, True, False, True)
        self.assertEqual(pw.sent[4:], ["backup", False])
        self.assertTrue(sc.holding())

    def test_file_from_an_older_version_counts(self):
        with open(sc.PW_HOLD_FILE, "w") as f:
            json.dump({"v": 2}, f)
        pw = FakePowerwall()
        self.run_hold(pw, True)
        self.assertEqual(pw.sent, [])


if __name__ == "__main__":
    unittest.main()
