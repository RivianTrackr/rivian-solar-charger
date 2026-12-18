"""Settings window for the Solar Charger menu bar extra (native AppKit form)."""
from __future__ import annotations

import copy
from datetime import datetime

import objc
from AppKit import (
    NSApplication, NSBackingStoreBuffered, NSButton, NSButtonTypeSwitch, NSDatePicker,
    NSDatePickerElementFlagHourMinute, NSDatePickerStyleTextFieldAndStepper, NSFont,
    NSFontWeightSemibold, NSGridView, NSGridCell, NSGridCellPlacementTrailing, NSLayoutAttributeFirstBaseline,
    NSNumberFormatter, NSStackView, NSStepper, NSTextField, NSUserInterfaceLayoutOrientationHorizontal,
    NSUserInterfaceLayoutOrientationVertical, NSView, NSWindow, NSWindowStyleMaskClosable,
    NSWindowStyleMaskTitled, NSColor, NSStackViewGravityTrailing, NSBezelStyleRounded, NSEdgeInsetsMake,
    NSSegmentedControl,
)
from Foundation import NSMakeRect, NSObject


class NumberField(NSObject):
    """A small number field with a stepper and a unit, like System Settings."""

    def initWithValue_min_max_step_unit_(self, value, lo, hi, step, unit):
        self = objc.super(NumberField, self).init()
        fmt = NSNumberFormatter.alloc().init()
        fmt.setMinimum_(lo)
        fmt.setMaximum_(hi)
        fmt.setAllowsFloats_(False)
        self.field = NSTextField.textFieldWithString_(str(int(value)))
        self.field.setFormatter_(fmt)
        self.field.setAlignment_(2)  # right
        self.field.widthAnchor().constraintEqualToConstant_(56).setActive_(True)
        self.stepper = NSStepper.alloc().init()
        self.stepper.setMinValue_(lo)
        self.stepper.setMaxValue_(hi)
        self.stepper.setIncrement_(step)
        self.stepper.setIntegerValue_(int(value))
        self.stepper.setTarget_(self)
        self.stepper.setAction_("stepped:")
        self.field.setDelegate_(self)
        parts = [self.field, self.stepper]
        if unit:
            parts.append(NSTextField.labelWithString_(unit))
        self.view = NSStackView.stackViewWithViews_(parts)
        self.view.setSpacing_(4)
        return self

    def stepped_(self, sender):
        self.field.setIntegerValue_(sender.integerValue())

    def controlTextDidChange_(self, note):
        self.stepper.setIntegerValue_(self.field.integerValue())

    @objc.python_method
    def value(self) -> int:
        return int(self.field.integerValue())


def time_picker(hhmm: str) -> NSDatePicker:
    p = NSDatePicker.alloc().init()
    p.setDatePickerStyle_(NSDatePickerStyleTextFieldAndStepper)
    p.setDatePickerElements_(NSDatePickerElementFlagHourMinute)
    p.setBezeled_(True)
    h, m = map(int, hhmm.split(":"))
    from Foundation import NSDate, NSCalendar
    cal = NSCalendar.currentCalendar()
    comps = cal.components_fromDate_(0x4 | 0x8 | 0x10 | 0x20 | 0x40, NSDate.date())
    comps.setHour_(h)
    comps.setMinute_(m)
    p.setDateValue_(cal.dateFromComponents_(comps))
    return p


def picker_hhmm(p: NSDatePicker) -> str:
    from Foundation import NSCalendar
    comps = NSCalendar.currentCalendar().components_fromDate_(0x20 | 0x40, p.dateValue())
    return f"{comps.hour():02d}:{comps.minute():02d}"


def section(title: str) -> NSTextField:
    t = NSTextField.labelWithString_(title)
    t.setFont_(NSFont.systemFontOfSize_weight_(13, NSFontWeightSemibold))
    return t


def note(text: str) -> NSTextField:
    t = NSTextField.wrappingLabelWithString_(text)
    t.setFont_(NSFont.systemFontOfSize_(11))
    t.setTextColor_(NSColor.secondaryLabelColor())
    t.setPreferredMaxLayoutWidth_(250)
    return t


def decimal_field(value: float, lo: float, hi: float) -> NSTextField:
    fmt = NSNumberFormatter.alloc().init()
    fmt.setNumberStyle_(1)  # decimal
    fmt.setMinimum_(lo)
    fmt.setMaximum_(hi)
    fmt.setMaximumFractionDigits_(4)
    fmt.setUsesGroupingSeparator_(False)
    f = NSTextField.textFieldWithString_("")
    f.setFormatter_(fmt)
    f.setDoubleValue_(float(value))
    f.setAlignment_(2)
    f.widthAnchor().constraintEqualToConstant_(100).setActive_(True)
    return f


def make_grid(rows: list, empty) -> NSGridView:
    grid = NSGridView.gridViewWithViews_(rows)
    grid.setRowSpacing_(8)
    grid.setColumnSpacing_(10)
    grid.columnAtIndex_(0).setXPlacement_(NSGridCellPlacementTrailing)
    grid.setRowAlignment_(NSLayoutAttributeFirstBaseline)
    for i, r in enumerate(rows):
        if r[1] is empty and r[0] is not empty:  # section titles span both columns
            grid.mergeCellsInHorizontalRange_verticalRange_((0, 2), (i, 1))
            grid.cellAtColumnIndex_rowIndex_(0, i).setXPlacement_(2)  # leading
            if i:
                grid.rowAtIndex_(i).setTopPadding_(10)
    return grid


class SettingsWindow(NSObject):
    """Shows config.json as a form. on_save(new_cfg) -> error string or None."""

    def initWithConfig_onSave_extras_(self, cfg, on_save, extras):
        """extras: {"accounts": {"rivian": text, "tesla": text}, "on_signin": fn(kind)}"""
        self = objc.super(SettingsWindow, self).init()
        self.cfg = copy.deepcopy(cfg)
        self.on_save = on_save
        self.extras = extras or {}
        b = self.cfg["backup"]
        w = self.cfg.setdefault("weather", {})
        for k, v in {"enabled": True, "sunny_hours": 4, "sunny_start_percent": 70,
                     "charge_when_no_sun": True, "grid_not_powerwalls": True,
                     "refresh_minutes": 60}.items():
            w.setdefault(k, v)

        self.pw_start = NumberField.alloc().initWithValue_min_max_step_unit_(
            self.cfg["pw_start_percent"], 50, 100, 1, "%")
        self.pw_stop = NumberField.alloc().initWithValue_min_max_step_unit_(
            self.cfg["pw_stop_percent"], 20, 100, 1, "%")
        self.margin = NumberField.alloc().initWithValue_min_max_step_unit_(
            self.cfg["margin_w"], 0, 3000, 100, "W")
        self.min_a = NumberField.alloc().initWithValue_min_max_step_unit_(self.cfg["min_amps"], 8, 48, 1, "A")
        self.max_a = NumberField.alloc().initWithValue_min_max_step_unit_(self.cfg["max_amps"], 8, 48, 1, "A")
        self.cars = []
        for v in self.cfg["vehicles"]:
            cb = NSButton.checkboxWithTitle_target_action_(v["name"], None, None)
            cb.setState_(1 if v.get("enabled", True) else 0)
            self.cars.append(cb)
        self.backup_on = NSButton.checkboxWithTitle_target_action_("Top up a low car overnight", None, None)
        self.backup_on.setState_(1 if b["enabled"] else 0)
        self.floor = NumberField.alloc().initWithValue_min_max_step_unit_(b["floor_percent"], 10, 90, 5, "%")
        self.b_amps = NumberField.alloc().initWithValue_min_max_step_unit_(b["amps"], 8, 48, 1, "A")
        self.b_start = time_picker(b["start"])
        self.b_end = time_picker(b["end"])
        self.wx_on = NSButton.checkboxWithTitle_target_action_("Use the sun forecast", None, None)
        self.wx_on.setState_(1 if w["enabled"] else 0)
        self.wx_start = NumberField.alloc().initWithValue_min_max_step_unit_(
            w["sunny_start_percent"], 30, 100, 5, "%")
        self.wx_full = NSButton.checkboxWithTitle_target_action_(
            "Charge to the limit once the sun is done", None, None)
        self.wx_full.setState_(1 if w["charge_when_no_sun"] else 0)
        self.wx_grid = NSButton.checkboxWithTitle_target_action_(
            "Use the grid for it, not the Powerwalls", None, None)
        self.wx_grid.setState_(1 if w["grid_not_powerwalls"] else 0)

        def label(t):
            return NSTextField.labelWithString_(t)

        empty = NSGridCell.emptyContentView()
        times = NSStackView.stackViewWithViews_([self.b_start, label("to"), self.b_end])
        cars = NSStackView.stackViewWithViews_(self.cars)
        cars.setSpacing_(16)
        rows = [
            [section("When to charge"), empty],
            [label("Start when Powerwalls reach"), self.pw_start.view],
            [label("Stop when they fall below"), self.pw_stop.view],
            [label("Keep for the house"), self.margin.view],
            [empty, note("Extra solar above home use plus this amount goes to the car.")],
            [section("Weather"), empty],
            [empty, self.wx_on],
            [label("On a sunny day, start at"), self.wx_start.view],
            [empty, self.wx_full],
            [empty, self.wx_grid],
            [empty, note(f"Sunny means {w['sunny_hours']} or more hours of sun still to come. On those days "
                         "charging pauses 10% below the sunny start. Once no more sun is expected "
                         "today, and until sunrise, each car charges to its own limit "
                         "at the backup amps below. To keep the Powerwalls out of it, their backup reserve "
                         "is raised to their current level while a car charges, then put back.")],
            [section("Charging speed"), empty],
            [label("Lowest"), self.min_a.view],
            [label("Highest"), self.max_a.view],
            [section("Cars"), empty],
            [label("Charge from solar"), cars],
            [section("Overnight backup"), empty],
            [empty, self.backup_on],
            [empty, note("Only used when the sun forecast is off.")],
            [label("If a car is below"), self.floor.view],
            [label("Between"), times],
            [label("Charge at"), self.b_amps.view],
        ]
        # Home & Accounts tab
        loc = self.cfg.get("home_location") or {}
        self.lat = decimal_field(loc.get("latitude", 0.0), -90, 90)
        self.lon = decimal_field(loc.get("longitude", 0.0), -180, 180)
        self.place = NSTextField.textFieldWithString_("")
        self.place.setPlaceholderString_("City, e.g. Orlando")
        self.place.widthAnchor().constraintEqualToConstant_(170).setActive_(True)
        find = NSButton.buttonWithTitle_target_action_("Find", self, "findPlace:")
        self.place_note = note("Used for the sun forecast. Two decimals are enough.")
        accounts = self.extras.get("accounts") or {}
        self.acct_rows = []
        acct_views = {}
        for kind, name in (("rivian", "Rivian"), ("tesla", "Tesla")):
            status = NSTextField.labelWithString_(accounts.get(kind, "Not signed in"))
            status.setTextColor_(NSColor.secondaryLabelColor())
            btn = NSButton.buttonWithTitle_target_action_(
                "Sign In Again…" if accounts.get(kind) == "Signed in" else "Sign In…", self, f"signIn{name}:")
            v = NSStackView.stackViewWithViews_([status, btn])
            v.setSpacing_(10)
            acct_views[kind] = v
        more_rows = [
            [section("Home"), empty],
            [label("Latitude"), self.lat],
            [label("Longitude"), self.lon],
            [label("Look up"), NSStackView.stackViewWithViews_([self.place, find])],
            [empty, self.place_note],
            [section("Accounts"), empty],
            [label("Rivian"), acct_views["rivian"]],
            [label("Tesla"), acct_views["tesla"]],
            [empty, note("Signing in opens a Terminal window on the Mac that runs the service, so "
                         "your password never goes through this app. Signing in to Rivian also "
                         "adds your cars. Reopen Settings afterwards to see them.")],
        ]

        self.error = note("")
        self.error.setTextColor_(NSColor.systemRedColor())
        cancel = NSButton.buttonWithTitle_target_action_("Cancel", self, "cancel:")
        cancel.setKeyEquivalent_("\x1b")
        save = NSButton.buttonWithTitle_target_action_("Save", self, "save:")
        save.setKeyEquivalent_("\r")
        buttons = NSStackView.alloc().init()
        buttons.setSpacing_(8)
        for v in (self.error, cancel, save):
            buttons.addView_inGravity_(v, NSStackViewGravityTrailing)

        self.grids = [make_grid(rows, empty), make_grid(more_rows, empty)]
        self.grids[1].setHidden_(True)
        self.tabs = NSSegmentedControl.segmentedControlWithLabels_trackingMode_target_action_(
            ["Charging", "Home & Accounts"], 0, self, "switchTab:")
        self.tabs.setSelectedSegment_(0)

        root = NSStackView.stackViewWithViews_([self.tabs, *self.grids, buttons])
        root.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
        root.setAlignment_(9)  # center x
        root.setSpacing_(18)
        root.setDetachesHiddenViews_(True)
        buttons.widthAnchor().constraintEqualToAnchor_(root.widthAnchor()).setActive_(True)
        # Pin the form inside a padded container; the window takes the container's size.
        self.container = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
        root.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.container.addSubview_(root)
        for a, b, k in ((root.topAnchor(), self.container.topAnchor(), 16),
                        (root.leadingAnchor(), self.container.leadingAnchor(), 24),
                        (self.container.trailingAnchor(), root.trailingAnchor(), 24),
                        (self.container.bottomAnchor(), root.bottomAnchor(), 20)):
            a.constraintEqualToAnchor_constant_(b, k).setActive_(True)
        # Same width for both tabs: the wider one sets it.
        self.grids[1].setHidden_(False)
        self.grids[0].setHidden_(True)
        self.container.layoutSubtreeIfNeeded()
        w1 = self.container.fittingSize().width
        self.grids[0].setHidden_(False)
        self.grids[1].setHidden_(True)
        self.container.layoutSubtreeIfNeeded()
        size = self.container.fittingSize()
        self.width = max(size.width, w1)
        self.container.widthAnchor().constraintEqualToConstant_(self.width).setActive_(True)

        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.width, size.height), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered, False)
        self.window.setTitle_("Solar Charger Settings")
        self.window.setContentView_(self.container)
        self.window.setReleasedWhenClosed_(False)
        self.window.center()
        return self

    def switchTab_(self, sender):
        i = sender.selectedSegment()
        for n, g in enumerate(self.grids):
            g.setHidden_(n != i)
        self.container.layoutSubtreeIfNeeded()
        h = self.container.fittingSize().height
        f = self.window.frame()
        top = f.origin.y + f.size.height
        frame = self.window.frameRectForContentRect_(NSMakeRect(0, 0, self.width, h))
        self.window.setFrame_display_animate_(
            NSMakeRect(f.origin.x, top - frame.size.height, frame.size.width, frame.size.height), True, True)

    def findPlace_(self, _):
        import json as _json
        import urllib.parse
        import urllib.request
        q = self.place.stringValue().strip()
        if not q:
            return
        try:
            url = ("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&format=json&name="
                   + urllib.parse.quote(q))
            req = urllib.request.Request(url, headers={"User-Agent": "solar-charger"})
            with urllib.request.urlopen(req, timeout=8) as r:
                hit = (_json.load(r).get("results") or [None])[0]
        except Exception:
            hit = None
        if not hit:
            self.place_note.setStringValue_(f"Couldn't find {q}. Try a nearby city.")
            return
        self.lat.setDoubleValue_(round(hit["latitude"], 2))
        self.lon.setDoubleValue_(round(hit["longitude"], 2))
        where = ", ".join(x for x in (hit.get("name"), hit.get("admin1"), hit.get("country_code")) if x)
        self.place_note.setStringValue_(f"Found {where}. Save to use it.")

    def signInRivian_(self, _):
        (self.extras.get("on_signin") or (lambda k: None))("rivian")

    def signInTesla_(self, _):
        (self.extras.get("on_signin") or (lambda k: None))("tesla")

    @objc.python_method
    def show(self):
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    def cancel_(self, _):
        self.window.close()

    def save_(self, _):
        c = self.cfg
        c["pw_start_percent"] = self.pw_start.value()
        c["pw_stop_percent"] = self.pw_stop.value()
        c["margin_w"] = self.margin.value()
        c["min_amps"] = self.min_a.value()
        c["max_amps"] = self.max_a.value()
        for v, cb in zip(c["vehicles"], self.cars):
            v["enabled"] = bool(cb.state())
        b = c["backup"]
        b["enabled"] = bool(self.backup_on.state())
        b["floor_percent"] = self.floor.value()
        b["amps"] = self.b_amps.value()
        b["start"], b["end"] = picker_hhmm(self.b_start), picker_hhmm(self.b_end)
        w = c["weather"]
        w["enabled"] = bool(self.wx_on.state())
        w["sunny_start_percent"] = self.wx_start.value()
        w["charge_when_no_sun"] = bool(self.wx_full.state())
        w["grid_not_powerwalls"] = bool(self.wx_grid.state())
        c["home_location"] = {"latitude": round(self.lat.doubleValue(), 4),
                              "longitude": round(self.lon.doubleValue(), 4)}
        w.pop("cloudy_backup_floor_percent", None)
        w.pop("cloudy_charge_to_limit", None)

        problem = validate(c)
        if problem:
            self.error.setStringValue_(problem)
            return
        err = self.on_save(c)
        if err:
            self.error.setStringValue_(err)
            return
        self.window.close()


def validate(c: dict) -> str | None:
    loc = c.get("home_location") or {}
    if not (loc.get("latitude") or loc.get("longitude")):
        return "Set your home location under Home & Accounts."
    if c["pw_stop_percent"] >= c["pw_start_percent"]:
        return "Stop level must be below the start level."
    if c["min_amps"] > c["max_amps"]:
        return "Lowest amps can't be above highest."
    if c["backup"]["start"] == c["backup"]["end"]:
        return "Backup start and end can't match."
    return None
