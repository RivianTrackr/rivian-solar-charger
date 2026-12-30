"""Settings window for the Solar Charger for Rivian menu bar extra, in the style of System Settings:
toolbar tabs, grouped rows with the label on the left and the control on the right, and
changes that save as you make them."""
from __future__ import annotations

import copy
import threading

import objc
from AppKit import (
    NSApplication, NSBackingStoreBuffered, NSBox, NSButton, NSColor, NSDatePicker,
    NSDatePickerElementFlagHourMinute, NSDatePickerStyleTextFieldAndStepper, NSFont, NSFontWeightSemibold,
    NSImage, NSNumberFormatter, NSPopUpButton, NSStackView,
    NSStepper, NSSwitch, NSTextField, NSToolbar, NSToolbarItem, NSUserInterfaceLayoutOrientationVertical,
    NSView, NSWindow, NSWindowStyleMaskClosable, NSWindowStyleMaskTitled,
)
from Foundation import NSEdgeInsetsMake, NSMakeRect, NSObject
from PyObjCTools import AppHelper

from logic import top_up_target

# after sunset: (choice, menu title, help)
NIGHT = [("limit", "To their limit", "Once no more sun is expected today and your panels have gone quiet, each "
                                     "car charges to its own limit before morning."),
         ("low", "Only if they're low", "A low car gets a top-up overnight. Otherwise your cars wait for the sun."),
         ("none", "Not at all", "Your cars only charge from extra solar.")]
WIDTH = 500          # content width of every tab
TABS = [("charging", "Charging", "bolt.car"),
        ("sun", "Sun & Night", "sun.max"),
        ("home", "Home", "house"),
        ("advanced", "Advanced", "gearshape.2")]


# ---------- controls ----------

class NumberField(NSObject):
    """A small number field with a stepper and a unit, like System Settings.
    on_change() runs after a step or when typing ends."""

    def initWithValue_min_max_step_unit_(self, value, lo, hi, step, unit):
        self = objc.super(NumberField, self).init()
        self.lo, self.hi, self.on_change = lo, hi, None
        fmt = NSNumberFormatter.alloc().init()
        fmt.setMinimum_(lo)
        fmt.setMaximum_(hi)
        fmt.setAllowsFloats_(False)
        self.field = NSTextField.textFieldWithString_(str(int(value)))
        self.field.setFormatter_(fmt)
        self.field.setAlignment_(2)  # right
        self.field.widthAnchor().constraintEqualToConstant_(52).setActive_(True)
        self.field.setDelegate_(self)
        self.stepper = NSStepper.alloc().init()
        self.stepper.setMinValue_(lo)
        self.stepper.setMaxValue_(hi)
        self.stepper.setIncrement_(step)
        self.stepper.setIntegerValue_(int(value))
        self.stepper.setTarget_(self)
        self.stepper.setAction_("stepped:")
        parts = [self.field, self.stepper]
        if unit:
            u = NSTextField.labelWithString_(unit)
            u.setTextColor_(NSColor.secondaryLabelColor())
            parts.append(u)
        self.view = NSStackView.stackViewWithViews_(parts)
        self.view.setSpacing_(4)
        return self

    def stepped_(self, sender):
        self.field.setIntegerValue_(sender.integerValue())
        self.changed()

    def controlTextDidChange_(self, note):
        self.stepper.setIntegerValue_(self.field.integerValue())

    def controlTextDidEndEditing_(self, note):
        self.changed()

    @objc.python_method
    def changed(self):
        if self.on_change:
            self.on_change()

    @objc.python_method
    def setEnabled(self, on: bool):
        self.field.setEnabled_(on)
        self.stepper.setEnabled_(on)

    @objc.python_method
    def value(self) -> int:
        return max(self.lo, min(self.hi, int(self.field.integerValue())))


def time_picker(hhmm: str) -> NSDatePicker:
    from Foundation import NSCalendar, NSDate
    p = NSDatePicker.alloc().init()
    p.setDatePickerStyle_(NSDatePickerStyleTextFieldAndStepper)
    p.setDatePickerElements_(NSDatePickerElementFlagHourMinute)
    p.setBezeled_(True)
    h, m = map(int, hhmm.split(":"))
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


def switch(on: bool) -> NSSwitch:
    s = NSSwitch.alloc().init()
    s.setControlSize_(1)  # small, as in System Settings
    s.setState_(1 if on else 0)
    return s


def label(text: str, secondary: bool = False) -> NSTextField:
    t = NSTextField.labelWithString_(text)
    if secondary:
        t.setTextColor_(NSColor.secondaryLabelColor())
    return t


def footnote(text: str) -> NSTextField:
    t = NSTextField.wrappingLabelWithString_(text)
    t.setFont_(NSFont.systemFontOfSize_(NSFont.smallSystemFontSize()))
    t.setTextColor_(NSColor.secondaryLabelColor())
    t.setPreferredMaxLayoutWidth_(WIDTH - 20)
    return t


def hint(text: str) -> NSTextField:
    """Help line under a row's label."""
    t = footnote(text)
    t.setPreferredMaxLayoutWidth_(290)
    return t


def kw(amps: int) -> str:
    return f"{amps} A is about {amps * 240 / 1000:.1f} kW."


# ---------- layout ----------

def row(title: str, control: NSView, help: str | NSTextField | None = None) -> NSView:
    """One line of a group: the label (with optional help below it) on the left, the control
    on the right."""
    name = label(title)
    if help is not None:
        h = help if isinstance(help, NSTextField) else hint(help)
        name = NSStackView.stackViewWithViews_([name, h])
        name.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
        name.setAlignment_(1)  # leading
        name.setSpacing_(2)
    spacer = NSView.alloc().init()
    spacer.setContentHuggingPriority_forOrientation_(1, 0)  # takes the slack, so the control sits right
    for v in (name, control):
        v.setContentHuggingPriority_forOrientation_(750, 0)
    r = NSStackView.stackViewWithViews_([name, spacer, control])
    r.setDistribution_(0)  # fill
    pad = 10 if help is not None else 7
    r.setEdgeInsets_(NSEdgeInsetsMake(pad, 12, pad, 12))
    r.heightAnchor().constraintGreaterThanOrEqualToConstant_(40).setActive_(True)
    for v in (name, control):  # keep the padding even when the help text wraps
        v.topAnchor().constraintGreaterThanOrEqualToAnchor_constant_(r.topAnchor(), pad).setActive_(True)
        r.bottomAnchor().constraintGreaterThanOrEqualToAnchor_constant_(v.bottomAnchor(), pad).setActive_(True)
    return r


def group(rows: list[NSView], lines: dict) -> NSBox:
    """Rounded group with hairlines between rows. lines gets the one above each row, to hide with it."""
    box = NSBox.alloc().init()
    box.setBoxType_(4)  # custom
    box.setTitlePosition_(0)  # no title
    box.setCornerRadius_(10)
    box.setBorderWidth_(0.5)
    box.setBorderColor_(NSColor.separatorColor())
    fill = getattr(NSColor, "quaternarySystemFillColor", None)
    box.setFillColor_(fill() if fill else NSColor.controlBackgroundColor())
    box.setContentViewMargins_((0, 0))
    stack = NSStackView.alloc().init()
    stack.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
    stack.setSpacing_(0)
    for i, r in enumerate(rows):
        if i:
            line = NSBox.alloc().init()
            line.setBoxType_(2)  # separator
            lines[id(r)] = line
            stack.addArrangedSubview_(line)
            line.leadingAnchor().constraintEqualToAnchor_constant_(stack.leadingAnchor(), 12).setActive_(True)
            line.trailingAnchor().constraintEqualToAnchor_constant_(stack.trailingAnchor(), -12).setActive_(True)
        stack.addArrangedSubview_(r)
        r.widthAnchor().constraintEqualToAnchor_(stack.widthAnchor()).setActive_(True)
    box.setContentView_(stack)
    return box


def night_choice(c: dict) -> str:
    """What happens after sunset: "limit", "low" or "none". Charging to the limit needs the forecast."""
    w = c["weather"]
    if w["enabled"] and w["charge_when_no_sun"]:
        return "limit"
    return "low" if c["backup"]["enabled"] else "none"


def set_night_choice(c: dict, choice: str) -> None:
    """With "limit", topping up a low car stays on for when the forecast can't be reached."""
    c["weather"]["charge_when_no_sun"] = choice == "limit"
    c["backup"]["enabled"] = choice != "none"


def page(sections: list, error: NSTextField, lines: dict | None = None) -> NSView:
    """sections: [(header, [rows], footer text or view or None)]. Returns a padded view."""
    col = NSStackView.alloc().init()
    col.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
    col.setAlignment_(1)  # leading
    col.setSpacing_(6)
    for i, (header, rows, foot) in enumerate(sections):
        h = label(header)
        h.setFont_(NSFont.systemFontOfSize_weight_(13, NSFontWeightSemibold))
        col.addArrangedSubview_(h)
        if i:
            col.setCustomSpacing_afterView_(6, h)
            prev = col.arrangedSubviews()[-2]
            col.setCustomSpacing_afterView_(20, prev)
        g = group(rows, {} if lines is None else lines)
        col.addArrangedSubview_(g)
        g.widthAnchor().constraintEqualToConstant_(WIDTH).setActive_(True)
        if foot is not None:
            f = footnote(foot) if isinstance(foot, str) else foot
            col.addArrangedSubview_(f)
    col.addArrangedSubview_(error)
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH + 40, 10))
    col.setTranslatesAutoresizingMaskIntoConstraints_(False)
    view.addSubview_(col)
    for a, b, k in ((col.topAnchor(), view.topAnchor(), 20),
                    (col.leadingAnchor(), view.leadingAnchor(), 20),
                    (view.trailingAnchor(), col.trailingAnchor(), 20),
                    (view.bottomAnchor(), col.bottomAnchor(), 20)):
        a.constraintEqualToAnchor_constant_(b, k).setActive_(True)
    return view


# ---------- window ----------

class SettingsWindow(NSObject):
    """Shows config.json as a settings window. Every change is saved through
    on_save(new_cfg) -> error string or None, which may be slow (SSH), so it runs off the main thread.
    extras: {"accounts": {"rivian": text, "tesla": text}, "on_signin": fn(kind),
             "service_on": bool, "on_log": fn(), "on_restore": fn(), "on_update": fn(),
             "version": text}"""

    def initWithConfig_onSave_extras_(self, cfg, on_save, extras):
        self = objc.super(SettingsWindow, self).init()
        self.cfg = copy.deepcopy(cfg)
        self.on_save = on_save
        self.extras = extras or {}
        self.saving = threading.Lock()
        b = self.cfg["backup"]
        w = self.cfg.setdefault("weather", {})
        for k, v in {"enabled": True, "sunny_hours": 4, "sunny_start_percent": 70,
                     "charge_when_no_sun": True, "grid_not_powerwalls": True,
                     "grid_wait": False, "grid_start": "23:00",
                     "refresh_minutes": 60}.items():
            w.setdefault(k, v)
        self.errors = []

        def num(value, lo, hi, step, unit):
            n = NumberField.alloc().initWithValue_min_max_step_unit_(value, lo, hi, step, unit)
            n.on_change = self.changed
            return n

        def sw(on):
            s = switch(on)
            s.setTarget_(self)
            s.setAction_("changed:")
            return s

        def err():
            e = footnote("")
            e.setTextColor_(NSColor.systemRedColor())
            e.setHidden_(True)
            self.errors.append(e)
            return e

        # Charging
        self.pw_start = num(self.cfg["pw_start_percent"], 50, 100, 1, "%")
        self.pw_stop = num(self.cfg["pw_stop_percent"], 20, 100, 1, "%")
        self.margin = num(self.cfg["margin_w"], 0, 3000, 100, "W")
        self.min_a = num(self.cfg["min_amps"], 8, 48, 1, "A")
        self.max_a = num(self.cfg["max_amps"], 8, 48, 1, "A")
        self.min_kw, self.max_kw = hint(""), hint("")
        self.cars = [sw(v.get("enabled", True)) for v in self.cfg["vehicles"]]
        car_rows = [row(v["name"], s) for v, s in zip(self.cfg["vehicles"], self.cars)] or \
            [row("No cars yet", label("Sign in to Rivian on the Home tab", True))]
        charging = page([
            ("When to charge from solar", [
                row("Start when the Powerwalls reach", self.pw_start.view,
                    "The house comes first. A car only gets solar once the Powerwalls are this full."),
                row("Stop when they fall below", self.pw_stop.view,
                    "Pauses the car if the Powerwalls start draining while it charges."),
                row("Keep for the house", self.margin.view,
                    "Solar held back so small changes in home use don't come from the Powerwalls.")],
             None),
            ("Charging speed from solar", [row("Lowest", self.min_a.view, self.min_kw),
                                          row("Highest", self.max_a.view, self.max_kw)],
             "The car's speed follows the extra solar, between these two. With less extra solar "
             "than the lowest speed needs, the car waits."),
            ("Cars to charge", car_rows, "A car that's off keeps its own Rivian schedule."),
        ], err())

        # Sun & Night
        self.wx_on = sw(w["enabled"])
        self.wx_start = num(w["sunny_start_percent"], 30, 100, 5, "%")
        self.night_cfg = {k: copy.deepcopy(self.cfg[k]) for k in ("weather", "backup")}
        self.night_lines = {}
        self.night = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 0, 0), False)
        self.night.addItemsWithTitles_([t for _, t, _ in NIGHT])
        self.night.menu().setAutoenablesItems_(False)
        self.night.setTarget_(self)
        self.night.setAction_("nightChosen:")
        self.night_help = hint("")
        self.wx_grid = sw(w["grid_not_powerwalls"])
        self.floor = num(b["floor_percent"], 10, 90, 5, "%")
        self.top_to = num(top_up_target(b), 15, 100, 5, "%")
        self.b_start = time_picker(b["start"])
        self.b_end = time_picker(b["end"])
        self.grid_wait = sw(w["grid_wait"])
        self.grid_start = time_picker(w["grid_start"])
        for p in (self.b_start, self.b_end, self.grid_start):
            p.setTarget_(self)
            p.setAction_("changed:")
        self.b_amps = num(b["amps"], 8, 48, 1, "A")
        self.b_kw = hint("")
        times = NSStackView.stackViewWithViews_([self.b_start, label("to", True), self.b_end])
        times.setSpacing_(6)
        self.low_rows = [row("If a car is below", self.floor.view),
                         row("Charge it to", self.top_to.view),
                         row("Between", times)]
        self.start_row = row("Don't start before", self.grid_start)
        self.limit_rows = [row("Wait for a cheaper rate", self.grid_wait,
                               "For electric plans that cost more in the evening."),
                           self.start_row]
        self.grid_rows = [row("Charging speed", self.b_amps.view, self.b_kw),
                          row("Charge from the grid, not the Powerwalls", self.wx_grid,
                              "While a car charges, the Powerwalls switch to Backup-only with grid "
                              "charging off, then back to your own settings.")]
        sun = page([
            ("Sun forecast", [
                row("Use the sun forecast", self.wx_on,
                    "Checks how much sun is still coming today at your home location."),
                row("Sunny-day start", self.wx_start.view,
                    f"With {w['sunny_hours']} or more hours of sun still to come, a car starts "
                    "charging when the Powerwalls reach this level instead, since the sun "
                    "will still fill them.")],
             None),
            ("After sunset", [
                row("Charge my cars", self.night, self.night_help),
                *self.low_rows, *self.limit_rows, *self.grid_rows],
             None),
        ], err(), self.night_lines)

        # Home
        loc = self.cfg.get("home_location") or {}
        self.lat = decimal_field(loc.get("latitude", 0.0), -90, 90)
        self.lon = decimal_field(loc.get("longitude", 0.0), -180, 180)
        for f in (self.lat, self.lon):
            f.setTarget_(self)
            f.setAction_("changed:")
            f.cell().setSendsActionOnEndEditing_(True)
        self.place = NSTextField.textFieldWithString_("")
        self.place.setPlaceholderString_("City")
        self.place.widthAnchor().constraintEqualToConstant_(160).setActive_(True)
        self.place.setTarget_(self)
        self.place.setAction_("findPlace:")
        find = NSButton.buttonWithTitle_target_action_("Find", self, "findPlace:")
        lookup = NSStackView.stackViewWithViews_([self.place, find])
        lookup.setSpacing_(6)
        self.place_note = footnote("Used for the sun forecast. Two decimals are enough.")
        restore = NSButton.buttonWithTitle_target_action_("Restore…", self, "restoreSchedules:")
        restore.setEnabled_(not self.extras.get("service_on"))
        accounts = self.extras.get("accounts") or {}
        self.awake = sw(self.cfg.get("keep_awake", True))
        self.auto_update = sw(self.cfg.get("auto_update", True))
        updates = NSStackView.stackViewWithViews_([
            NSButton.buttonWithTitle_target_action_("What's New", self, "whatsNew:"),
            NSButton.buttonWithTitle_target_action_("Check Now", self, "checkUpdates:")])
        updates.setSpacing_(8)
        acct_rows = []
        for kind, name in (("rivian", "Rivian"), ("tesla", "Tesla")):
            state = accounts.get(kind, "Not signed in")
            status = label(state, True)
            if state == "Sign-in expired":
                status.setTextColor_(NSColor.systemOrangeColor())
            btn = NSButton.buttonWithTitle_target_action_(
                "Sign In Again…" if state == "Signed in" else "Sign In…", self, f"signIn{name}:")
            v = NSStackView.stackViewWithViews_([status, btn])
            v.setSpacing_(10)
            acct_rows.append(row(name, v))
        home = page([
            ("Location", [row("Latitude", self.lat), row("Longitude", self.lon), row("Look up", lookup)],
             self.place_note),
            ("Accounts", acct_rows,
             "Signing in opens a Terminal window on the Mac that runs the service, so your password "
             "never goes through this app. Signing in to Rivian also adds your cars."),
        ], err())

        advanced = page([
            ("Updates", [
                row("Install automatically", self.auto_update,
                    "New versions from GitHub install by themselves, only while no car is charging. "
                    "When this is off, you're told about them instead."),
                row(f"Version {self.extras.get('version', '')}", updates),
            ], None),
            ("Sleep", [
                row("Keep the Mac awake", self.awake,
                    "While Solar Charger is on and the Mac is plugged in. Closing a laptop's lid "
                    "still puts it to sleep."),
            ], "Before the Mac sleeps, your cars and Powerwalls go back to their own settings."),
            ("Troubleshooting", [
                row("Activity log", NSButton.buttonWithTitle_target_action_("Show Log", self, "showLog:"),
                    "Every check, minute by minute, and what it did."),
                row("Original schedules", restore,
                    "Puts back the charging schedules your cars had before. Turn Solar Charger off first."
                    if self.extras.get("service_on") else
                    "Puts back the charging schedules your cars had before."),
            ], None),
        ], err())

        self.pages = {"charging": charging, "sun": sun, "home": home, "advanced": advanced}
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH + 40, 300), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        tb = NSToolbar.alloc().initWithIdentifier_("solar-charger-settings")
        tb.setDelegate_(self)
        tb.setAllowsUserCustomization_(False)
        self.window.setToolbar_(tb)
        self.window.setToolbarStyle_(2)  # preference
        tb.setSelectedItemIdentifier_("charging")
        self.tab = "charging"
        self.select("charging", animate=False)
        self.update_enabled()
        self.window.center()
        return self

    # toolbar
    def toolbarAllowedItemIdentifiers_(self, tb):
        return [t[0] for t in TABS]

    def toolbarDefaultItemIdentifiers_(self, tb):
        return [t[0] for t in TABS]

    def toolbarSelectableItemIdentifiers_(self, tb):
        return [t[0] for t in TABS]

    def toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(self, tb, ident, flag):
        for key, title, symbol in TABS:
            if key == ident:
                item = NSToolbarItem.alloc().initWithItemIdentifier_(key)
                item.setLabel_(title)
                item.setImage_(NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, title))
                item.setTarget_(self)
                item.setAction_("pickTab:")
                return item
        return None

    def pickTab_(self, item):
        self.select(item.itemIdentifier(), animate=True)

    @objc.python_method
    def select(self, key: str, animate: bool):
        self.tab, view = key, self.pages[key]
        self.window.setTitle_(next(t[1] for t in TABS if t[0] == key))
        view.layoutSubtreeIfNeeded()
        size = view.fittingSize()
        old = self.window.frame()
        new = self.window.frameRectForContentRect_(NSMakeRect(0, 0, WIDTH + 40, size.height))
        top = old.origin.y + old.size.height
        self.window.setContentView_(NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 1, 1)))
        self.window.setFrame_display_animate_(
            NSMakeRect(old.origin.x, top - new.size.height, new.size.width, new.size.height), True, animate)
        self.window.setContentView_(view)

    @objc.python_method
    def show(self):
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    # saving
    def nightChosen_(self, sender):
        set_night_choice(self.night_cfg, NIGHT[sender.indexOfSelectedItem()][0])
        self.changed()

    def changed_(self, _):
        self.changed()

    @objc.python_method
    def changed(self):
        self.update_enabled()
        NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "saveNow:", None)
        self.performSelector_withObject_afterDelay_("saveNow:", None, 0.4)

    @objc.python_method
    def update_enabled(self):
        wx = bool(self.wx_on.state())
        self.wx_start.setEnabled(wx)
        choice = night_choice({**self.night_cfg, "weather": {**self.night_cfg["weather"], "enabled": wx}})
        i = [k for k, _, _ in NIGHT].index(choice)
        self.night.selectItemAtIndex_(i)
        self.night.itemAtIndex_(0).setEnabled_(wx)
        self.night_help.setStringValue_(NIGHT[i][2] + ("" if wx else " Charging to the limit needs the sun forecast."))
        shown = {id(r): choice == "low" for r in self.low_rows}
        shown |= {id(r): choice == "limit" for r in self.limit_rows}
        shown |= {id(r): choice != "none" for r in self.grid_rows}
        shown[id(self.start_row)] = choice == "limit" and bool(self.grid_wait.state())
        moved = False
        for r in (*self.low_rows, *self.limit_rows, *self.grid_rows):
            hide = not shown[id(r)]
            moved |= r.isHidden() != hide
            r.setHidden_(hide)
            self.night_lines[id(r)].setHidden_(hide)
        if moved and self.tab == "sun":
            self.select("sun", animate=True)
        self.min_kw.setStringValue_(kw(self.min_a.value()))
        self.max_kw.setStringValue_(kw(self.max_a.value()))
        self.b_kw.setStringValue_(kw(self.b_amps.value()))

    @objc.python_method
    def collect(self) -> dict:
        c = copy.deepcopy(self.cfg)
        c["pw_start_percent"] = self.pw_start.value()
        c["pw_stop_percent"] = self.pw_stop.value()
        c["margin_w"] = self.margin.value()
        c["min_amps"] = self.min_a.value()
        c["max_amps"] = self.max_a.value()
        for v, s in zip(c["vehicles"], self.cars):
            v["enabled"] = bool(s.state())
        b = c["backup"]
        b["enabled"] = self.night_cfg["backup"]["enabled"]
        b["floor_percent"], b["target_percent"] = self.floor.value(), self.top_to.value()
        b["amps"] = self.b_amps.value()
        b["start"], b["end"] = picker_hhmm(self.b_start), picker_hhmm(self.b_end)
        w = c["weather"]
        w["enabled"] = bool(self.wx_on.state())
        w["sunny_start_percent"] = self.wx_start.value()
        w["charge_when_no_sun"] = self.night_cfg["weather"]["charge_when_no_sun"]
        w["grid_not_powerwalls"] = bool(self.wx_grid.state())
        w["grid_wait"] = bool(self.grid_wait.state())
        w["grid_start"] = picker_hhmm(self.grid_start)
        w.pop("cloudy_backup_floor_percent", None)
        w.pop("cloudy_charge_to_limit", None)
        c["keep_awake"] = bool(self.awake.state())
        c["auto_update"] = bool(self.auto_update.state())
        c["home_location"] = {"latitude": round(self.lat.doubleValue(), 4),
                              "longitude": round(self.lon.doubleValue(), 4)}
        return c

    def saveNow_(self, _):
        c = self.collect()
        problem = validate(c)
        self.show_error(problem)
        if problem or c == self.cfg:
            return
        self.cfg = c

        def work():
            with self.saving:
                err = self.on_save(copy.deepcopy(c))
            if err:
                AppHelper.callAfter(self.show_error, err)
        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def show_error(self, text):
        for e in self.errors:
            e.setStringValue_(text or "")
            e.setHidden_(not text)

    def windowWillClose_(self, note):
        self.window.makeFirstResponder_(None)  # ends typing, which saves that field
        NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "saveNow:", None)
        self.saveNow_(None)

    # home tab actions
    def findPlace_(self, _):
        import json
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
                hit = (json.load(r).get("results") or [None])[0]
        except Exception:
            hit = None
        if not hit:
            self.place_note.setStringValue_(f"Couldn't find {q}. Try a nearby city.")
            return
        self.lat.setDoubleValue_(round(hit["latitude"], 2))
        self.lon.setDoubleValue_(round(hit["longitude"], 2))
        where = ", ".join(x for x in (hit.get("name"), hit.get("admin1"), hit.get("country_code")) if x)
        self.place_note.setStringValue_(f"Using {where}.")
        self.changed()

    def showLog_(self, _):
        (self.extras.get("on_log") or (lambda: None))()

    def checkUpdates_(self, _):
        (self.extras.get("on_update") or (lambda: None))()

    def whatsNew_(self, _):
        (self.extras.get("on_whats_new") or (lambda: None))()

    def restoreSchedules_(self, _):
        (self.extras.get("on_restore") or (lambda: None))()

    def signInRivian_(self, _):
        (self.extras.get("on_signin") or (lambda k: None))("rivian")

    def signInTesla_(self, _):
        (self.extras.get("on_signin") or (lambda k: None))("tesla")


def validate(c: dict) -> str | None:
    loc = c.get("home_location") or {}
    if not (loc.get("latitude") or loc.get("longitude")):
        return "Set your home location under Home."
    if c["pw_stop_percent"] >= c["pw_start_percent"]:
        return "The stop level must be below the start level. Not saved yet."
    if c["min_amps"] > c["max_amps"]:
        return "Lowest amps can't be above highest. Not saved yet."
    if c["backup"]["enabled"] and c["backup"]["floor_percent"] >= top_up_target(c["backup"]):
        return "The overnight top-up has to charge to more than its low level. Not saved yet."
    if c["backup"]["start"] == c["backup"]["end"]:
        return "The overnight start and end can't match. Not saved yet."
    return None
