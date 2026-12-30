"""The one "After sunset" choice in Settings, and how it's saved."""
import copy
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from settings import NIGHT, SettingsWindow, night_choice, set_night_choice, validate  # noqa: E402

CFG = json.load(open(os.path.join(HERE, "config.example.json")))
CFG["home_location"] = {"latitude": 1.0, "longitude": 1.0}


def cfg(forecast=True, to_limit=True, top_up=True):
    c = copy.deepcopy(CFG)
    c["weather"].update(enabled=forecast, charge_when_no_sun=to_limit)
    c["backup"]["enabled"] = top_up
    return c


class NightChoice(unittest.TestCase):
    def window(self, c):
        return SettingsWindow.alloc().initWithConfig_onSave_extras_(c, lambda c: None, {})

    def pick(self, w, choice):
        w.night.selectItemAtIndex_([k for k, _, _ in NIGHT].index(choice))
        set_night_choice(w.night_cfg, choice)
        w.update_enabled()

    def shown(self, w):
        return [r in w_rows and not r.isHidden() for w_rows in (w.low_rows, w.limit_rows, w.grid_rows)
                for r in w_rows]

    def test_reads_older_settings(self):
        self.assertEqual(night_choice(cfg()), "limit")
        self.assertEqual(night_choice(cfg(top_up=False)), "limit")
        self.assertEqual(night_choice(cfg(to_limit=False)), "low")
        self.assertEqual(night_choice(cfg(to_limit=False, top_up=False)), "none")
        self.assertEqual(night_choice(cfg(forecast=False)), "low")   # the limit needs the forecast
        self.assertEqual(night_choice(cfg(forecast=False, top_up=False)), "none")

    def test_opening_changes_nothing(self):
        for a in (True, False):
            for b in (True, False):
                for f in (True, False):
                    c = cfg(f, a, b)
                    self.assertEqual(self.window(c).collect(), {**c, "auto_update": True})

    def test_each_choice_saves_and_shows_its_own_rows(self):
        w = self.window(cfg())
        for choice, rows in (("low", [True] * 3 + [False] * 2 + [True] * 2),
                             ("none", [False] * 7),
                             ("limit", [False] * 3 + [True, False] + [True] * 2)):
            self.pick(w, choice)
            out = w.collect()
            self.assertEqual((night_choice(out), validate(out)), (choice, None))
            self.assertEqual(self.shown(w), rows, choice)
        w.grid_wait.setState_(1)
        w.update_enabled()
        self.assertFalse(w.start_row.isHidden())

    def test_turning_the_forecast_off_and_on_keeps_the_choice(self):
        w = self.window(cfg())
        w.wx_on.setState_(0)
        w.update_enabled()
        self.assertEqual((w.night.titleOfSelectedItem(), w.night.itemAtIndex_(0).isEnabled()),
                         ("Only if they're low", False))
        w.wx_on.setState_(1)
        w.update_enabled()
        self.assertEqual(w.night.titleOfSelectedItem(), "To their limit")


if __name__ == "__main__":
    unittest.main()
