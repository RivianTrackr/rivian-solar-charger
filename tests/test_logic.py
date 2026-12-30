import json
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic import Car, Reading, State, decide, top_up_target  # noqa: E402

CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.example.json")))
NOON = datetime(2026, 12, 18, 12, 0)
NIGHT = datetime(2026, 12, 18, 1, 0)


def rd(solar=8000, load=1000, pw=100, charging=False, batt=50, limit=85, other=None, sun=None):
    cars = [Car("R2", charging, batt, limit)]
    cars.append(other or Car("R1S", False, 70, 70))  # full and unplugged by default
    return Reading(solar, load, pw, cars, sun)


SUNNY = {"sun_left_today_h": 6, "sun_today_h": 8, "sun_tomorrow_h": 8, "sunrise": "07:10", "sunset": "17:35"}
CLOUDY = {"sun_left_today_h": 1, "sun_today_h": 1, "sun_tomorrow_h": 1, "sunrise": "07:10", "sunset": "17:35"}
DONE = {"sun_left_today_h": 0, "sun_today_h": 6, "sun_tomorrow_h": 8, "sunrise": "07:10", "sunset": "17:35"}


class Logic(unittest.TestCase):
    def run_checks(self, reading, st, n, now=NOON):
        for _ in range(n):
            d = decide(reading, st, CFG, now)
            st = d.state
        return d

    def test_waits_for_three_checks_then_starts_at_surplus_amps(self):
        d = self.run_checks(rd(), State(), 2)
        self.assertEqual(d.mode, "idle")
        d = self.run_checks(rd(), d.state, 1)
        self.assertEqual(d.mode, "solar")
        # 8000 - 1000 - 300 margin = 6700 W / 250 = 26 A
        self.assertEqual(d.amps, 26)

    def test_no_start_until_powerwalls_nearly_full(self):
        d = self.run_checks(rd(pw=90), State(), 5)
        self.assertEqual(d.mode, "idle")

    def test_keeps_going_down_to_stop_level(self):
        st = State(mode="solar", amps=20)
        d = decide(rd(pw=88, charging=True, load=6000), st, CFG, NOON)
        self.assertEqual(d.mode, "solar")
        d = decide(rd(pw=84, charging=True, load=6000), st, CFG, NOON)
        self.assertEqual(d.mode, "idle")

    def test_car_draw_is_not_counted_as_house_load(self):
        # Car at 20 A (5000 W) inside 6000 W load -> house 1000 W -> still 26 A
        st = State(mode="solar", amps=20, last_change=0)
        d = decide(rd(load=6000, charging=True), st, CFG, NOON)
        self.assertEqual(d.amps, 26)

    def test_cloud_drops_amps_at_once(self):
        st = State(mode="solar", amps=26, last_change=NOON.timestamp())
        d = decide(rd(solar=4000, load=7500, charging=True), st, CFG, NOON)
        # house = 7500 - 6500 = 1000, surplus 2700 -> 10 A
        self.assertEqual(d.amps, 10)

    def test_raises_are_rate_limited(self):
        st = State(mode="solar", amps=10, last_change=NOON.timestamp() - 30)
        d = decide(rd(load=3500, charging=True), st, CFG, NOON)
        self.assertEqual(d.amps, 10)

    def test_stops_after_five_low_checks(self):
        st = State(mode="solar", amps=8)
        low = rd(solar=1500, load=3000, charging=True)
        d = self.run_checks(low, st, 4)
        self.assertEqual((d.mode, d.amps), ("solar", 8))
        d = self.run_checks(low, d.state, 1)
        self.assertEqual(d.mode, "idle")

    def test_full_car_goes_idle(self):
        d = decide(rd(batt=85), State(mode="solar", amps=20), CFG, NOON)
        self.assertEqual(d.mode, "idle")

    def test_overnight_backup_below_floor(self):
        d = decide(rd(solar=0, pw=30, batt=35), State(), CFG, NIGHT)
        self.assertEqual((d.mode, d.amps), ("backup", 32))
        d = decide(rd(solar=0, pw=30, batt=42, charging=True), d.state, CFG, NIGHT)
        self.assertEqual(d.mode, "backup")   # overshoot to 45%
        d = decide(rd(solar=0, pw=30, batt=46, charging=True), d.state, CFG, NIGHT)
        self.assertEqual(d.mode, "idle")

    def test_no_backup_above_floor_or_in_daytime(self):
        self.assertEqual(decide(rd(solar=0, pw=30, batt=60), State(), CFG, NIGHT).mode, "idle")
        self.assertEqual(decide(rd(solar=0, pw=30, batt=20), State(), CFG, NOON).mode, "idle")


    def test_unplugged_car_is_left_alone(self):
        r = rd(batt=60, other=Car("R1S", False, 70, 70))
        r.cars[0].plugged = False
        d = self.run_checks(r, State(), 3)
        self.assertEqual((d.mode, d.reason), ("idle", "no car plugged in"))

    def test_both_cars_get_the_window_when_both_need_charge(self):
        d = self.run_checks(rd(other=Car("R1S", False, 50, 70)), State(), 3)
        self.assertEqual(d.mode, "solar")
        self.assertEqual(sorted(d.targets), ["R1S", "R2"])

    def test_full_car_is_left_out(self):
        d = self.run_checks(rd(), State(), 3)
        self.assertEqual(d.targets, ["R2"])

    def test_second_car_alone_works(self):
        d = self.run_checks(rd(batt=85, other=Car("R1S", False, 50, 70)), State(), 3)
        self.assertEqual((d.mode, d.targets), ("solar", ["R1S"]))

    def test_two_cars_drawing_keeps_only_the_emptier(self):
        st = State(mode="solar", amps=10, last_change=0)
        d = decide(rd(load=6000, charging=True, batt=60, other=Car("R1S", True, 40, 70)), st, CFG, NOON)
        self.assertEqual(d.targets, ["R1S"])

    def test_backup_only_for_the_low_car(self):
        d = decide(rd(solar=0, pw=30, batt=60, other=Car("R1S", False, 30, 70)), State(), CFG, NIGHT)
        self.assertEqual((d.mode, d.targets), ("backup", ["R1S"]))

    def test_sunny_day_starts_at_lower_powerwall_level(self):
        self.assertEqual(self.run_checks(rd(pw=75, sun=CLOUDY), State(), 3).mode, "idle")
        self.assertEqual(self.run_checks(rd(pw=75, sun=SUNNY), State(), 3).mode, "solar")

    def test_no_forecast_keeps_normal_levels(self):
        self.assertEqual(self.run_checks(rd(pw=75), State(), 3).mode, "idle")

    def test_charges_to_limit_before_sunrise(self):
        night = rd(solar=0, pw=30, batt=70, limit=85, sun=SUNNY)     # NIGHT is before 07:10
        d = decide(night, State(), CFG, NIGHT)
        self.assertEqual(d.mode, "backup")
        self.assertIn("no more sun", d.reason)
        night.cars[0] = Car("R2", True, 85, 85)                    # reached its limit
        self.assertEqual(decide(night, d.state, CFG, NIGHT).mode, "idle")

    def test_charges_when_the_sun_is_done_for_the_day(self):
        evening = datetime(2026, 6, 1, 15, 0)
        self.assertEqual(decide(rd(solar=300, pw=50, sun=DONE), State(), CFG, evening).mode, "backup")
        self.assertEqual(decide(rd(solar=300, pw=50, sun=SUNNY), State(), CFG, evening).mode, "idle")

    def test_grid_charging_waits_for_the_start_time(self):
        cfg = {**CFG, "weather": {**CFG["weather"], "grid_wait": True, "grid_start": "23:00"}}
        r = rd(solar=0, pw=50, sun=DONE)
        at = lambda h, m=0: decide(r, State(), cfg, datetime(2026, 12, 18, h, m))  # noqa: E731
        self.assertEqual((at(18).mode, at(18).reason), ("idle", "waiting for 23:00 to charge from the grid"))
        self.assertEqual([at(22, 59).mode, at(23).mode, at(1).mode, at(7).mode],
                         ["idle", "backup", "backup", "backup"])
        cfg["weather"]["grid_start"] = "01:00"  # a start after midnight
        self.assertEqual([at(20).mode, at(0, 30).mode, at(1).mode], ["idle", "idle", "backup"])
        cfg["weather"]["grid_wait"] = False
        self.assertEqual(at(18).mode, "backup")

    def test_late_solar_still_counts_while_waiting(self):
        cfg = {**CFG, "weather": {**CFG["weather"], "grid_wait": True, "grid_start": "23:00"}}
        st = State()
        for _ in range(3):
            d = decide(rd(sun=DONE), st, cfg, datetime(2026, 12, 18, 16, 0))
            st = d.state
        self.assertEqual(d.mode, "solar")

    def drive(self, watts, st, start, sun=DONE):
        """One check a minute with these solar readings. Returns the mode after each."""
        modes = []
        for i, w in enumerate(watts):
            d = decide(rd(solar=w, pw=50, sun=sun), st, CFG, start + timedelta(minutes=i))
            st = d.state
            modes.append(d.mode)
        return modes, st

    def test_bright_but_cloudy_day_waits_for_the_panels(self):
        noon = datetime(2026, 12, 18, 13, 0)  # the forecast has no direct sun left
        modes, st = self.drive([8000] * 5 + [500] * 9, State(), noon)
        self.assertEqual(set(modes), {"idle"})                      # a short dim spell doesn't count
        modes, st = self.drive([500] * 5, st, noon + timedelta(minutes=14))
        self.assertEqual(modes[-1], "backup")                       # a long one does
        later = noon + timedelta(minutes=19)
        modes, st = self.drive([8000] * 5 + [500] + [8000] * 9, st, later)
        self.assertEqual(set(modes), {"backup"})                    # nor does a short bright one
        modes, _ = self.drive([8000] * 5, st, later + timedelta(minutes=15))
        self.assertEqual(modes[-1], "idle")

    def test_dim_day_charges_from_the_grid_at_once(self):
        modes, _ = self.drive([500], State(), datetime(2026, 12, 18, 13, 0))
        self.assertEqual(modes, ["backup"])

    def test_after_sunset_the_panels_dont_matter(self):
        modes, _ = self.drive([8000], State(), datetime(2026, 12, 18, 17, 35))
        self.assertEqual(modes, ["backup"])

    def test_solar_only_still_tops_up_a_low_car_overnight(self):
        weather = {**CFG["weather"], "charge_when_no_sun": False}
        cfg = {**CFG, "weather": weather}
        low = lambda batt, **kw: rd(solar=0, pw=50, batt=batt, sun=DONE, **kw)  # noqa: E731
        evening = datetime(2026, 12, 18, 21, 0)
        self.assertEqual(decide(low(10), State(), cfg, evening).mode, "idle")   # not until midnight
        d = decide(low(10), State(), cfg, NIGHT)
        self.assertEqual((d.mode, d.amps, d.targets), ("backup", 32, ["R2"]))
        self.assertEqual(decide(low(44, charging=True), d.state, cfg, NIGHT).mode, "backup")
        self.assertEqual(decide(low(45, charging=True), d.state, cfg, NIGHT).mode, "idle")
        self.assertEqual(decide(low(55), State(), cfg, NIGHT).mode, "idle")     # not a low car
        self.assertEqual(decide(low(10), State(), cfg, datetime(2026, 12, 18, 6, 30)).mode, "idle")
        cfg["backup"] = {**CFG["backup"], "target_percent": 60}                 # your own stopping point
        self.assertEqual(decide(low(59, charging=True), d.state, cfg, NIGHT).mode, "backup")
        self.assertEqual(decide(low(60, charging=True), d.state, cfg, NIGHT).mode, "idle")
        self.assertEqual(decide(low(50), State(), cfg, NIGHT).mode, "idle")     # still starts below 40%
        # with the top-up off too, only the sun charges a car
        cfg["backup"] = {**CFG["backup"], "enabled": False}
        self.assertEqual(decide(low(10), State(), cfg, NIGHT).mode, "idle")
        self.assertEqual(decide(low(10), State(), CFG, NIGHT).targets, ["R2"])  # to the limit when it's on
        self.assertIn("to the limit", decide(low(55), State(), CFG, NIGHT).reason)

    def test_top_up_target_of_older_settings(self):
        self.assertEqual(top_up_target({"floor_percent": 40, "overshoot_percent": 5}), 45)
        self.assertEqual(top_up_target({"floor_percent": 60, "overshoot_percent": 5, "target_percent": 80}), 80)
        self.assertEqual(top_up_target({"floor_percent": 60, "target_percent": 45}), 60)

    def test_without_forecast_uses_the_backup_floor(self):
        night = rd(solar=0, pw=30, batt=70)
        self.assertEqual(decide(night, State(), CFG, NIGHT).mode, "idle")   # above the 40% floor

if __name__ == "__main__":
    unittest.main()
