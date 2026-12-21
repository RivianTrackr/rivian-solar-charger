import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from solar_charger import DAYS, sched_key
except ImportError:  # a menu-bar-only install has no Tesla or Rivian libraries
    DAYS, sched_key = ["Monday"] * 7, None


def entry(start, dur, on, days=DAYS):
    return {"weekDays": days, "startTime": start, "duration": dur, "amperage": 48, "enabled": on}


@unittest.skipIf(sched_key is None, "service libraries not installed")
class SchedKeyTest(unittest.TestCase):
    def test_switched_off_entries_left_on_the_car_do_not_count(self):
        sent = [entry(0, 1440, True)]
        on_car = sent + [entry(1380, 360, False, DAYS[:5]), entry(0, 1440, False, DAYS[5:])]
        self.assertEqual(sched_key(sent), sched_key(on_car))

    def test_a_new_switched_on_entry_counts(self):
        self.assertNotEqual(sched_key([entry(0, 1440, True)]),
                            sched_key([entry(0, 1440, True), entry(1380, 360, True)]))


if __name__ == "__main__":
    unittest.main()
