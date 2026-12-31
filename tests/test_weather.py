"""The sun forecast (weather.summarize), from a clear winter day as Open-Meteo sends it."""
import unittest
from datetime import datetime

import weather

DAYS = ("2026-12-31", "2027-01-01")
# Minutes of sun in the hour BEFORE each time, which is how Open-Meteo counts: sunrise 07:18, sunset 17:40.
MINS = [0] * 8 + [21] + [60] * 9 + [21] + [0] * 5
DATA = {"hourly": {"time": [f"{d}T{h:02d}:00" for d in DAYS for h in range(24)],
                   "sunshine_duration": [m * 60 for m in MINS * 2]},
        "daily": {"time": list(DAYS), "sunshine_duration": [35000, 35000],
                  "sunrise": [f"{d}T07:18" for d in DAYS], "sunset": [f"{d}T17:40" for d in DAYS]}}


def at(hhmm: str) -> dict:
    return weather.summarize(DATA, datetime.fromisoformat(f"2026-12-31T{hhmm}"))


class SunTest(unittest.TestCase):
    def test_each_hour_holds_its_own_sun(self):
        for day in ("hourly_today", "hourly_tomorrow"):
            mins = at("12:00")[day]
            self.assertEqual((mins[6], mins[7], mins[8], mins[16], mins[17], mins[18]), (0, 21, 60, 60, 21, 0))

    def test_sun_left_runs_out_at_sunset(self):
        self.assertEqual(at("00:30")["sun_left_today_h"], 9.7)
        self.assertEqual(at("16:10")["sun_left_today_h"], 1.4)
        self.assertLess(at("17:10")["sun_left_today_h"], 0.5)
        self.assertEqual(at("17:40")["sun_left_today_h"], 0)

    def test_a_plugged_in_car_starts_at_sunset(self):
        from test_logic import CFG
        from logic import Car, Reading, State, decide
        cfg = {**CFG, "weather": {"enabled": True, "sunny_hours": 4, "sunny_start_percent": 70, "charge_when_no_sun": True}}
        now = datetime(2026, 12, 31, 17, 41)
        r = Reading(0, 1400, 92, [Car("A", False, 28, 70)], at("17:41"))
        self.assertEqual(decide(r, State(), cfg, now).mode, "backup")
