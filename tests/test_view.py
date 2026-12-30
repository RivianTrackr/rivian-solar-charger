"""The popover's view model (menubar.view). Needs PyObjC, so it runs on a Mac."""
import unittest
from datetime import datetime

try:
    import menubar
except ImportError:  # pragma: no cover
    menubar = None

SUN = {"sun_left_today_h": 0.0, "sunrise": "07:13", "sunset": "17:34", "sun_today_h": 7, "sun_tomorrow_h": 6,
       "hourly_today": [0] * 24, "hourly_tomorrow": [0] * 9 + [60, 60, 60, 40, 30] + [0] * 10}
CARS = [{"name": "A", "battery": 53, "limit": 70, "charging": True, "plugged": True, "pct_per_h": 8.5},
        {"name": "B", "battery": 48, "limit": 80, "charging": False, "plugged": True, "state": "charging_ready"}]
STATUS = {"mode": "backup", "amps": 32, "solar_w": 0, "home_w": 8800, "grid_w": 8800, "powerwall": 60,
          "reason": "no more sun today", "cars": CARS, "sun": SUN, "grid": "UP", "hold": True,
          "today": {"day": "2026-12-19", "solar_kwh": 0, "grid_kwh": 10}, "checked_at": "2099-01-01T00:00:00"}
NIGHT = datetime(2026, 12, 19, 22, 0)


@unittest.skipIf(menubar is None, "needs PyObjC")
class ViewTest(unittest.TestCase):
    def setUp(self):
        menubar.CFG.clear()
        menubar.CFG.update({"pw_start_percent": 95, "weather": {"enabled": True},
                            "vehicles": [{"id": "1", "name": "A"}, {"id": "2", "name": "B"},
                                         {"id": "3", "name": "C", "enabled": False}]})

    def view(self, status, on=True, now=NIGHT):
        snap = {"reachable": True, "on": on, "status": status, "files": {"rivian.json", ".pypowerwall.auth"}}
        return menubar.view(snap, now=now)

    def test_night_grid_charge(self):
        v = self.view(STATUS)
        self.assertEqual(v["hero"]["sky"], "night")
        self.assertEqual(v["hero"]["pill"]["text"], "8.0 kW from the grid")
        a, b, c = v["hero"]["cars"]
        self.assertEqual(a["meta"], "Charging to 70%, done around 12:00 AM")
        self.assertEqual(b["tag"], "Next up")
        self.assertEqual(c["meta"], "Uses Rivian's own schedule")
        self.assertEqual(v["tiles"][1]["note"], "Kept for home")
        self.assertEqual(v["today"][1]["fun"], "About 25 miles")
        # two cars at night: the forecast is one line, no chart
        self.assertEqual(v["sun"]["meta"], "6 h of sun, best 9 AM to noon")
        self.assertNotIn("bars", v["sun"])

    def test_outage_and_off(self):
        v = self.view({**STATUS, "mode": "idle", "grid": "DOWN", "reason": "grid down"})
        self.assertEqual(v["subtitle"], "Grid outage, charging paused")
        v = self.view(STATUS, on=False)
        self.assertEqual(v["hero"]["pill"]["text"], "Off, cars use their own schedules")
        self.assertEqual(v["today"], [])

    def test_expired_sign_in(self):
        snap = {"reachable": True, "on": True, "files": {"rivian.json", ".pypowerwall.auth"},
                "status": {**STATUS, "error": "Tesla read failed", "alert": "The Tesla sign-in may have expired."}}
        v = menubar.view(snap, now=NIGHT)
        self.assertEqual(v["hero"]["action"]["msg"], "signin:tesla")
        self.assertEqual(v["subtitle"], "Tesla sign-in expired")

    def test_waiting_for_the_grid_start_time(self):
        cars = [{**CARS[0], "charging": False}]
        v = self.view({**STATUS, "mode": "idle", "hold": False, "cars": cars,
                       "reason": "waiting for 23:00 to charge from the grid"})
        self.assertEqual(v["subtitle"], "Grid charging starts at 11:00 PM")
        self.assertEqual(v["hero"]["cars"][0]["meta"], "Plugged in, starts at 11:00 PM")

    def test_night_waits_for_the_sun_at_tomorrows_level(self):
        idle = {**STATUS, "mode": "idle", "hold": False, "reason": "idle: Powerwalls 80% of 95%",
                "cars": [{**CARS[0], "charging": False}]}
        v = self.view(idle)
        self.assertEqual(v["subtitle"], "Waiting for the sun")
        self.assertEqual(v["hero"]["note"], "Charging starts tomorrow once the Powerwalls are at 70% and there's extra solar.")
        # after midnight the same sun counts as today's
        early = self.view({**idle, "sun": {**SUN, "sun_left_today_h": 6}}, now=datetime(2026, 12, 20, 1, 0))
        self.assertIn("starts today once the Powerwalls are at 70%", early["hero"]["note"])
        # a cloudy tomorrow, or no forecast: the normal level
        self.assertIn("at 95%", self.view({**idle, "sun": {**SUN, "sun_tomorrow_h": 2}})["hero"]["note"])
        self.assertIn("at 95%", self.view({**idle, "sun": None})["hero"]["note"])
        # by day nothing changes
        noon = self.view({**idle, "sun": {**SUN, "sun_left_today_h": 5}}, now=datetime(2026, 12, 19, 12, 0))
        self.assertEqual(noon["subtitle"], "Waiting for Powerwalls to reach 70%")

    def test_night_with_a_low_car(self):
        menubar.CFG["weather"]["charge_when_no_sun"] = False
        menubar.CFG["backup"] = {"enabled": True, "start": "00:00", "end": "06:00", "floor_percent": 40}
        low = {**STATUS, "mode": "idle", "hold": False, "reason": "idle: Powerwalls 80% of 95%",
               "cars": [{**CARS[0], "charging": False, "battery": 30}]}
        self.assertEqual((self.view(low)["subtitle"], self.view(low)["hero"]["note"]), ("Low car charges at 12:00 AM", None))
        self.assertEqual(self.view(low, now=datetime(2026, 12, 20, 6, 30))["subtitle"], "Waiting for the sun")
        menubar.CFG["backup"]["enabled"] = False
        self.assertEqual(self.view(low)["subtitle"], "Waiting for the sun")

    def test_car_away_from_home(self):
        cars = [{**CARS[0], "charging": False, "plugged": False, "away": True, "charging_away": True},
                {**CARS[1], "plugged": False, "away": True, "charging_away": False}]
        a, b, _ = self.view({**STATUS, "mode": "idle", "cars": cars})["hero"]["cars"]
        self.assertEqual((a["meta"], b["meta"]), ("Charging away from home", "Away from home"))

    def test_hour_names(self):
        self.assertEqual([menubar.hour_name(h) for h in (0, 7, 12, 18)], ["midnight", "7 AM", "noon", "6 PM"])


if __name__ == "__main__":
    unittest.main()
