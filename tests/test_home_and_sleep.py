import asyncio
import logging
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import power  # noqa: E402
try:
    import solar_charger as sc
except ImportError:  # a Mac that only shows the menu doesn't have the service's libraries
    sc = None

CITY = {"latitude": 40.0, "longitude": -100.0}           # made-up places
HOME = {"latitude": 40.05, "longitude": -100.05}         # about 7 km from the city's center
NEAR = {"latitude": 40.0515, "longitude": -100.0510}     # under 200 m from home
AWAY = {"latitude": 40.2, "longitude": -100.2}


class PowerTest(unittest.TestCase):
    def test_sleep_always_goes_ahead(self):
        for message, calls in ((power.CAN_SLEEP, ["allow"]), (power.WILL_SLEEP, ["sleep", "allow"]),
                               (power.POWERED_ON, ["wake"])):
            seen = []
            power.handle(message, lambda: seen.append("sleep"), lambda: seen.append("wake"),
                         lambda: seen.append("allow"))
            self.assertEqual(seen, calls)
        seen = []
        logging.disable(logging.CRITICAL)
        power.handle(power.WILL_SLEEP, lambda: 1 / 0, None, lambda: seen.append("allow"))
        logging.disable(logging.NOTSET)
        self.assertEqual(seen, ["allow"])

    @unittest.skipUnless(sys.platform == "darwin", "needs macOS")
    def test_macos_accepts_the_watch(self):
        self.assertTrue(power.watch(lambda: None, lambda: None))


@unittest.skipIf(sc is None, "service libraries not installed")
class HomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old, sc.HOME_FILE = sc.HOME_FILE, os.path.join(self.tmp.name, "home.json")
        self.c = sc.Charger.__new__(sc.Charger)
        self.c.cfg, self.c.original, self.c.cars = {"home_location": CITY}, {}, {"1": {"gps": None}}

    def tearDown(self):
        sc.HOME_FILE = self.old
        self.tmp.cleanup()

    def test_only_a_city_never_counts_as_away(self):
        self.c.cars["1"]["gps"] = AWAY
        self.assertTrue(self.c.at_home("1"))

    def test_tesla_address_tells_home_from_away_and_places_the_schedule(self):
        sc.write_private(sc.HOME_FILE, HOME)
        for gps, home in ((None, True), (NEAR, True), (AWAY, False)):
            self.c.cars["1"]["gps"] = gps
            self.assertEqual(self.c.at_home("1"), home)
            self.assertEqual(self.c.home("1"), HOME)

    def test_the_point_near_the_car_wins(self):
        sc.write_private(sc.HOME_FILE, HOME)
        self.c.original["1"] = [{"location": AWAY}]  # a schedule saved at an old address
        self.c.cars["1"]["gps"] = NEAR
        self.assertEqual(self.c.home("1"), HOME)

    def test_log_hides_private_details(self):
        text = sc.redact('{"location": {"latitude": 40.05, "longitude": -100.05}, "din": "1234567-00-A--TG12"} '
                         "/energy_sites/998877/operation?latitude=40.0&longitude=-100.0 me@example.com 32 A")
        for secret in ("40.0", "100.0", "TG12", "998877", "example"):
            self.assertNotIn(secret, text)
        self.assertIn("32 A", text)
        self.assertNotIn("TG99", sc.redact("gateway 7654321-21-M--TG99 busy"))


@unittest.skipIf(sc is None, "service libraries not installed")
class SleepTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.c = sc.Charger.__new__(sc.Charger)
        self.c.asleep = self.c.resumed = False
        self.c.awake_ticks, self.c.tesla_ok_at, self.c.caffeinate = 0, 0, None

    def tearDown(self):
        logging.disable(logging.NOTSET)

    def test_everything_goes_back_before_sleep_and_checks_wait(self):
        async def go():
            self.c.lock = asyncio.Lock()
            self.c.fall_back = mock.AsyncMock()
            await self.c.before_sleep()
        asyncio.run(go())
        self.c.fall_back.assert_awaited_once()
        for late in (3000, 0, 1, 2500, 0):  # short background wakes
            self.assertTrue(self.c.still_asleep(late))
        self.c.woke()
        self.assertFalse(self.c.still_asleep(0))
        self.assertTrue(self.c.resumed)
        self.assertAlmostEqual(self.c.tesla_ok_at, time.time(), delta=5)

    def test_ten_minutes_awake_counts_as_awake(self):
        self.c.asleep = True
        self.assertEqual([self.c.still_asleep(0) for _ in range(10)], [True] * 9 + [False])

    def test_caffeinate_follows_the_setting(self):
        self.c.cfg = {}
        self.c.keep_awake()
        p = self.c.caffeinate
        self.assertIsNone(p.poll())
        self.c.keep_awake()
        self.assertIs(self.c.caffeinate, p)
        self.c.cfg = {"keep_awake": False}
        self.c.keep_awake()
        self.assertIsNotNone(p.poll())


if __name__ == "__main__":
    unittest.main()
