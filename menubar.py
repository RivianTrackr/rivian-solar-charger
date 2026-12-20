"""Solar Charger for Rivian menu bar extra: a native macOS menu with SF Symbols.

Shows what the service is doing, live energy and car readings, and lets you
turn the service on or off, run a read-only check, open the log, or put the
cars' original charging schedules back.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from datetime import datetime

import objc
from AppKit import (
    NSAlert, NSAlertFirstButtonReturn, NSBezierPath, NSApplication, NSApplicationActivationPolicyAccessory,
    NSColor, NSControlSizeSmall, NSFont, NSFontWeightBold, NSFontWeightMedium, NSFontWeightSemibold, NSImage,
    NSImageSymbolConfiguration, NSImageView, NSLineBreakByTruncatingTail, NSMenu, NSMenuItem,
    NSProgressIndicator, NSProgressIndicatorStyleBar, NSStatusBar, NSSwitch, NSTextAlignmentCenter,
    NSTextAlignmentRight, NSTextField, NSVariableStatusItemLength, NSView, NSWorkspace,
)
from Foundation import NSMakeRect
from Foundation import NSURL, NSObject, NSTimer
from PyObjCTools import AppHelper

from settings import SettingsWindow
from version import __version__

HERE = os.path.dirname(os.path.abspath(__file__))
LABEL = "local.solar-charger"  # agents.SERVICE
STATUS = os.path.join(HERE, "status.json")
LOG = os.path.join(HERE, "logs", "solar-charger.log")
CFG = json.load(open(os.path.join(HERE, "config.json")))
VALUE_COLUMN = 230  # points, where right-aligned values end


# ---------- data ----------
# With --remote HOST, every command runs on HOST over SSH (key-based, e.g. over Tailscale),
# so a second Mac shows and controls the Mac that runs the service. The folder is assumed
# to be at the same path on both Macs.
REMOTE = None
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ControlMaster=auto",
       "-o", "ControlPath=~/.ssh/cm-solar-%r@%h:%p", "-o", "ControlPersist=10m"]


def sh(cmd: str, timeout: float = 15) -> subprocess.CompletedProcess:
    """Run a shell command on the service's Mac: here, or over SSH. Exit 255 means unreachable."""
    args = [*SSH, REMOTE, cmd] if REMOTE else ["/bin/zsh", "-c", cmd]
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 255, "", "timed out")


def snapshot() -> dict:
    """{"reachable", "on", "status"} in one round trip."""
    r = sh(f"launchctl print gui/$(id -u)/{LABEL} >/dev/null 2>&1 && echo ON || echo OFF; "
           f"echo @@@; cat {STATUS} 2>/dev/null; echo @@@; cat {HERE}/config.json; "
           f"echo @@@; ls -a {HERE}/.secrets 2>/dev/null")
    if r.returncode == 255 or not r.stdout:
        return {"reachable": False, "on": False, "status": {}}
    parts = r.stdout.split("@@@\n")

    def load(i):
        try:
            return json.loads(parts[i]) if len(parts) > i and parts[i].strip() else {}
        except ValueError:
            return {}
    cfg = load(2)
    if cfg:
        CFG.clear()
        CFG.update(cfg)
    files = set(parts[3].split()) if len(parts) > 3 else set()
    return {"reachable": True, "on": parts[0].strip() == "ON", "status": load(1), "files": files}


def account_status(snap: dict) -> dict:
    files, s = snap.get("files") or set(), snap.get("status") or {}
    alert = (s.get("alert") or "") + (s.get("error") or "")
    def one(has, name):
        if not has:
            return "Not signed in"
        return "Sign-in expired" if name in alert and ("expired" in alert or "sign-in" in alert) else "Signed in"
    return {"rivian": one("rivian.json" in files, "Rivian"),
            "tesla": one(".pypowerwall.auth" in files, "Tesla")}


def open_signin(kind: str) -> None:
    """Sign in through a Terminal window, on the service's Mac (over SSH when remote)."""
    run = f"cd {HERE} && SOLAR_SIGNIN_WINDOW=1 ./signin.sh {kind}"
    cmd = f"ssh -t {REMOTE} '{run}'" if REMOTE else run
    folder = os.path.expanduser("~/Library/Caches/solar-charger")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"signin-{kind}.command")
    with open(path, "w") as f:
        f.write(f"#!/bin/zsh\nclear\n{cmd}\nexit\n")
    os.chmod(path, 0o700)
    subprocess.run(["open", path])


def save_config(cfg: dict) -> str | None:
    """Write config.json on the service's Mac. The service picks it up at its next check."""
    import base64
    # Keep cars added by a sign-in since the window opened; apply the form's on/off by id.
    fresh = sh(f"cat {HERE}/config.json")
    try:
        current = json.loads(fresh.stdout) if fresh.returncode == 0 and fresh.stdout.strip() else {}
    except ValueError:
        current = {}
    if current.get("vehicles"):
        on = {v["id"]: v.get("enabled", True) for v in cfg.get("vehicles", [])}
        cfg = {**cfg, "vehicles": [{**v, "enabled": on.get(v["id"], v.get("enabled", True))}
                                   for v in current["vehicles"]]}
    data = base64.b64encode((json.dumps(cfg, indent=2) + "\n").encode()).decode()
    r = sh(f"cd {HERE} && echo {data} | base64 -D > config.json.tmp && mv config.json.tmp config.json")
    if r.returncode != 0:
        return f"Couldn't save on {REMOTE}." if REMOTE else "Couldn't save the settings."
    CFG.clear()
    CFG.update(cfg)
    return None


def updated_text(iso: str | None) -> str:
    if not iso:
        return "No check yet"
    mins = int((datetime.now() - datetime.fromisoformat(iso)).total_seconds() // 60)
    if mins < 1:
        return "Updated just now"
    if mins < 60:
        return f"Updated {mins} min ago"
    return f"Updated {datetime.fromisoformat(iso):%b %-d, %-I:%M %p}"


def stale(iso: str | None, secs: int) -> bool:
    return not iso or (datetime.now() - datetime.fromisoformat(iso)).total_seconds() > secs


def summary(s: dict, on: bool, reachable: bool = True) -> str:
    """One plain sentence on what's happening."""
    if not reachable:
        return f"Can't reach {REMOTE}."
    if s.get("error"):
        return s["error"]
    if not on:
        return "Off"
    cars = s.get("cars") or []
    who = " and ".join([c["name"] for c in cars if c.get("charging")] or s.get("targets") or ["car"])
    mode, amps, reason = s.get("mode"), s.get("amps"), s.get("reason", "")
    if mode == "solar":
        return f"Charging {who} from solar at {amps} A"
    if mode == "backup":
        if "no more sun" in reason:
            return f"Grid charging {who}, no sun left"
        return f"Backup charging {who} at {amps} A"
    if "limits" in reason:
        return "Both cars are charged"
    if "fell to" in reason:
        return f"Paused, Powerwalls below {CFG['pw_stop_percent']}%"
    if "too low" in reason:
        return "Paused, not enough extra solar"
    if re.search(r"waiting \(\d/\d\)", reason):
        return "Extra solar found, starting soon"
    if "Powerwalls" in reason:
        return f"Waiting for Powerwalls to reach {start_level(s)}%"
    return "Waiting for extra solar" if reason else "Starting…"


def car_names() -> str:
    names = [v["name"] for v in CFG.get("vehicles", [])] or ["Your cars"]
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def weather_cfg() -> dict:
    return {"enabled": False, "sunny_hours": 4, "sunny_start_percent": 70,
            "charge_when_no_sun": True, "grid_not_powerwalls": True, "refresh_minutes": 60, **(CFG.get("weather") or {})}


def start_level(s: dict) -> int:
    """The Powerwall level that starts charging right now (lower on a sunny day)."""
    w, sun = weather_cfg(), s.get("sun")
    if w["enabled"] and sun and sun.get("sun_left_today_h", 0) >= w["sunny_hours"]:
        return min(CFG["pw_start_percent"], w["sunny_start_percent"])
    return CFG["pw_start_percent"]


def forecast_line(s: dict) -> tuple[str, str] | None:
    """(SF Symbol, sentence) for the menu, or None without a forecast."""
    w, sun = weather_cfg(), s.get("sun")
    if not (w["enabled"] and sun):
        return None
    sunny = w["sunny_hours"]
    def icon(h):
        return "sun.max" if h >= sunny else "cloud.sun" if h >= sunny / 2 else "cloud"
    def hrs(h):
        return "No sun" if h < 0.5 else f"{h:.0f} h of sun"
    if sun["sun_left_today_h"] >= 0.5:
        h = sun["sun_left_today_h"]
        when = "expected today" if h >= sun.get("sun_today_h", 0) - 0.1 else "left today"
        return icon(h), f"{hrs(h)} {when}"
    t = sun.get("sun_tomorrow_h")
    if t is None:
        return None
    return icon(t), f"{hrs(t)} expected tomorrow"


ALERTED = os.path.expanduser("~/Library/Application Support/solar-charger/alerted")


def notify_alert(s: dict) -> None:
    """A macOS notification once per new alert from the service (e.g. a sign-in expired)."""
    alert = s.get("alert") or ""
    try:
        last = open(ALERTED).read()
    except OSError:
        last = ""
    if alert == last:
        return
    os.makedirs(os.path.dirname(ALERTED), exist_ok=True)
    with open(ALERTED, "w") as f:
        f.write(alert)
    if alert:
        esc = alert.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e", f'display notification "{esc}" with title "Solar Charger for Rivian" '
                        f'sound name "Funk"'], capture_output=True, timeout=10)


def today_rows(s: dict) -> list[tuple[str, str]]:
    t = s.get("today") or {}
    if t.get("day") != datetime.now().strftime("%Y-%m-%d"):
        return []
    rows = [("From the sun today", f"{t.get('solar_kwh', 0):.1f} kWh")]
    if t.get("grid_kwh", 0) >= 0.05:
        rows.append(("Backup from the grid today", f"{t['grid_kwh']:.1f} kWh"))
    return rows


def watts(w: float) -> str:
    return f"{w / 1000:.1f} kW" if abs(w) >= 1000 else f"{w:.0f} W"


# ---------- menu helpers ----------
WIDTH, PAD = 300, 14


def text(value: str, x, y, w, h, size=13, weight=0.0, secondary=False, align=None) -> NSTextField:
    t = NSTextField.labelWithString_(value)
    t.setFrame_(NSMakeRect(x, y, w, h))
    t.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    t.setTextColor_(NSColor.secondaryLabelColor() if secondary else NSColor.labelColor())
    t.setLineBreakMode_(NSLineBreakByTruncatingTail)
    if align is not None:
        t.setAlignment_(align)
    return t


class BarView(NSView):
    """A battery bar drawn by hand, so it keeps its colors when the menu is hovered
    (the system progress bar turns accent blue once the menu window is active)."""
    value = 0.0
    green = False

    def drawRect_(self, _):
        b = self.bounds()
        r = b.size.height / 2
        NSColor.quaternaryLabelColor().setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r).fill()
        w = max(b.size.height, b.size.width * max(0.0, min(1.0, self.value)))
        (NSColor.systemGreenColor() if self.green else NSColor.secondaryLabelColor()).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, w, b.size.height), r, r).fill()


class ToggleView(NSView):
    """The switch from Control Center menus (Bluetooth, Wi-Fi), drawn by hand: a system
    switch inside a menu is never in a key window, so it stays gray instead of accent blue."""
    on = False
    enabled = True
    callback = None

    def drawRect_(self, _):
        b = self.bounds()
        r = b.size.height / 2
        track = NSColor.controlAccentColor() if self.on else NSColor.labelColor().colorWithAlphaComponent_(0.18)
        if not self.enabled:
            track = track.colorWithAlphaComponent_(track.alphaComponent() * 0.5)
        track.setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r).fill()
        inset = 2
        kw = b.size.width * 0.62  # the knob is a pill, as in macOS 26
        x = b.size.width - kw - inset if self.on else inset
        knob = NSMakeRect(x, inset, kw, b.size.height - 2 * inset)
        NSColor.whiteColor().colorWithAlphaComponent_(1.0 if self.enabled else 0.7).setFill()
        kr = knob.size.height / 2
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(knob, kr, kr).fill()

    def acceptsFirstMouse_(self, _):
        return True

    def mouseDown_(self, _):
        if self.enabled and self.callback:
            self.on = not self.on
            self.setNeedsDisplay_(True)
            self.callback(self.on)


class CircleIcon(NSView):
    """A symbol in a filled circle, like the device icons in the Bluetooth menu."""
    symbol_name = "car.side.fill"
    active = False

    def drawRect_(self, _):
        b = self.bounds()
        (NSColor.controlAccentColor() if self.active
         else NSColor.labelColor().colorWithAlphaComponent_(0.12)).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(b).fill()
        img = symbol(self.symbol_name, 12)
        if img is None:
            return
        tint = NSColor.whiteColor() if self.active else NSColor.labelColor()
        tinted = img.copy()
        tinted.lockFocus()
        tint.set()
        from AppKit import NSRectFillUsingOperation, NSCompositingOperationSourceAtop
        NSRectFillUsingOperation(NSMakeRect(0, 0, tinted.size().width, tinted.size().height),
                                 NSCompositingOperationSourceAtop)
        tinted.unlockFocus()
        w, h = img.size().width, img.size().height
        tinted.drawInRect_(NSMakeRect((b.size.width - w) / 2, (b.size.height - h) / 2, w, h))


def battery_symbol(pct: float, charging: bool) -> str:
    if charging:
        return "battery.100percent.bolt"
    for level in (100, 75, 50, 25):
        if pct >= level - 12.5:
            return f"battery.{level}percent"
    return "battery.0percent"


def view_item(view: NSView) -> NSMenuItem:
    it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("", None, "")
    it.setView_(view)
    return it


def symbol(name: str, size: float = 15) -> NSImage | None:
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Solar Charger for Rivian")
    if img is None:
        return None
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.0)
    img = img.imageWithSymbolConfiguration_(cfg)
    img.setTemplate_(True)
    return img


def confirm(title: str, text: str, ok: str) -> bool:
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    a = NSAlert.alloc().init()
    a.setMessageText_(title)
    a.setInformativeText_(text)
    a.addButtonWithTitle_(ok)
    a.addButtonWithTitle_("Cancel")
    return a.runModal() == NSAlertFirstButtonReturn


# ---------- app ----------
class Controller(NSObject):
    def init(self):
        self = objc.super(Controller, self).init()
        self.busy = False
        self.snap = {"reachable": True, "on": False, "status": {}}
        self.polling = False
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.menu.setDelegate_(self)
        self.item.setMenu_(self.menu)
        self.drawIcon()
        self.poll_(None)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            30, self, "poll:", None, True)
        return self

    # fetch state off the main thread, then redraw
    def poll_(self, _):
        if self.polling:
            return
        self.polling = True

        def work():
            snap = snapshot()

            if snap["reachable"]:
                try:
                    notify_alert(snap["status"])
                except Exception:
                    pass

            def done():
                self.snap, self.polling = snap, False
                self.drawIcon()
            AppHelper.callAfter(done)
        threading.Thread(target=work, daemon=True).start()

    # status bar icon
    @objc.python_method
    def drawIcon(self):
        on, s, reach = self.snap["on"], self.snap["status"], self.snap["reachable"]
        if not reach:
            name = "wifi.exclamationmark"
        elif s.get("error") and on:
            name = "exclamationmark.triangle.fill"
        elif on and s.get("mode") in ("solar", "backup"):
            name = "bolt.car.fill"
        else:
            name = "sun.max.fill" if on else "sun.max"
        btn = self.item.button()
        img = symbol(name)
        if img is not None:
            btn.setImage_(img)
            btn.setTitle_("")
        else:
            btn.setTitle_("☀")
        btn.setAppearsDisabled_(not on or not reach)
        btn.setToolTip_(f"Solar Charger for Rivian: {summary(s, on, reach)}")

    # rebuild the menu each time it opens
    def menuNeedsUpdate_(self, menu):
        on, s, reach = self.snap["on"], self.snap["status"], self.snap["reachable"]
        self.poll_(None)
        # While the service is off nothing refreshes the numbers, so opening the
        # menu runs a quick read-only check when they're over 5 minutes old.
        if reach and not on and not self.busy and stale(s.get("checked_at"), 300):
            self.run_in_background(f"cd {HERE} && .venv/bin/python solar_charger.py --dry-run --once")
        menu.removeAllItems()

        # Header: title, switch, one line of status
        line = summary(s, on, reach)
        if reach and stale(s.get("checked_at"), 600) and s.get("checked_at"):
            line += f" · {updated_text(s['checked_at']).lower()}"
        head = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 48))
        head.addSubview_(text("Solar Charger for Rivian", PAD, 23, 200, 18, 13, NSFontWeightBold))
        head.addSubview_(text(line, PAD, 6, WIDTH - PAD - 70, 16, 12, secondary=True))
        sw = ToggleView.alloc().initWithFrame_(NSMakeRect(WIDTH - PAD - 54, 12, 54, 24))
        sw.on = on
        sw.enabled = reach and not self.busy
        sw.callback = lambda _on: self.switchFlipped_(None)
        head.addSubview_(sw)
        menu.addItem_(view_item(head))

        if reach and "solar_w" in s:
            menu.addItem_(NSMenuItem.separatorItem())
            # Energy: four columns, value over caption
            grid = s["grid_w"]
            stats = [(watts(s["solar_w"]), "Solar"), (watts(s["home_w"]), "Home"),
                     (watts(abs(grid)), "From grid" if grid >= 50 else "To grid" if grid <= -50 else "Grid"),
                     (f"{s['powerwall']:.0f}%", "Powerwalls")]
            ev = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 44))
            col = (WIDTH - 2 * PAD) / len(stats)
            for i, (val, cap) in enumerate(stats):
                x = PAD + i * col
                ev.addSubview_(text(val, x, 20, col, 18, 13, NSFontWeightMedium, align=NSTextAlignmentCenter))
                ev.addSubview_(text(cap, x, 4, col, 15, 11, secondary=True, align=NSTextAlignmentCenter))
            menu.addItem_(view_item(ev))

            fc = forecast_line(s)
            if fc:
                fv = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 24))
                img = symbol(fc[0], 12)
                if img is not None:
                    iv = NSImageView.imageViewWithImage_(img)
                    iv.setFrame_(NSMakeRect(PAD, 4, 16, 16))
                    iv.setContentTintColor_(NSColor.secondaryLabelColor())
                    fv.addSubview_(iv)
                fv.addSubview_(text(fc[1], PAD + 22, 4, WIDTH - 2 * PAD - 22, 16, 12, secondary=True))
                menu.addItem_(view_item(fv))

            # Vehicles: name, battery bar, percent (green bolt while charging)
            cars = s.get("cars") or []
            if cars:
                menu.addItem_(NSMenuItem.separatorItem())
            for c in cars:
                charging = bool(c.get("charging") and on)
                row = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 34))
                icon = CircleIcon.alloc().initWithFrame_(NSMakeRect(PAD - 1, 4, 26, 26))
                icon.symbol_name = "bolt.car.fill" if charging else "car.side.fill"
                icon.active = charging
                row.addSubview_(icon)
                row.addSubview_(text(c["name"], PAD + 34, 8, WIDTH - PAD - 34 - 90, 18, 13))
                row.addSubview_(text(f"{c['battery']:.0f}%", WIDTH - PAD - 80, 8, 44, 18, 13,
                                     secondary=True, align=NSTextAlignmentRight))
                img = symbol(battery_symbol(c["battery"], charging), 13)
                if img is not None:
                    iv = NSImageView.imageViewWithImage_(img)
                    iv.setFrame_(NSMakeRect(WIDTH - PAD - 32, 8, 32, 18))
                    iv.setContentTintColor_(NSColor.secondaryLabelColor())
                    row.addSubview_(iv)
                row.setToolTip_(f"{c['name']}: {c['battery']:.0f}%, limit {c['limit']:.0f}%"
                                + (", charging" if charging else ""))
                menu.addItem_(view_item(row))
            for label_, value in (today_rows(s) if on else []):
                tv = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 24))
                tv.addSubview_(text(label_, PAD, 4, 200, 16, 12, secondary=True))
                tv.addSubview_(text(value, WIDTH - PAD - 80, 4, 80, 16, 12, secondary=True,
                                    align=NSTextAlignmentRight))
                menu.addItem_(view_item(tv))

        menu.addItem_(NSMenuItem.separatorItem())
        for title, action, enabled in (
                ("Settings…", "openSettings:", reach),
                ("Show Log", "showLog:", reach),
                ("Restore Original Schedules…", "restore:", reach and not on and not self.busy)):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                title, action, {"openSettings:": ",", "showLog:": "l"}.get(action, ""))
            it.setTarget_(self)
            it.setEnabled_(enabled)
            menu.addItem_(it)
        menu.addItem_(NSMenuItem.separatorItem())
        about = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("About Solar Charger for Rivian", "about:", "")
        about.setTarget_(self)
        menu.addItem_(about)

    def switchFlipped_(self, sender):
        # Close the menu first, then ask; the switch snaps back if the answer is Cancel.
        self.menu.cancelTracking()
        AppHelper.callAfter(self.toggle_, sender)

    # actions
    def toggle_(self, _):
        if self.snap["on"]:
            if not confirm("Turn off Solar Charger for Rivian?",
                           f"{car_names()} go back to their original charging schedules.", "Turn Off"):
                return
            cmd = f"cd {HERE} && .venv/bin/python agents.py uninstall service"
        else:
            if not confirm("Turn on Solar Charger for Rivian?",
                           f"Whichever car is plugged in charges from extra solar once the Powerwalls "
                           f"reach {CFG['pw_start_percent']}%. For each car you charge from solar, turn off "
                           f"clean energy charging for home in the Rivian app first.", "Turn On"):
                return
            cmd = f"cd {HERE} && .venv/bin/python agents.py install service"
        self.run_in_background(cmd, "Couldn't change Solar Charger for Rivian")

    @objc.python_method
    def run_in_background(self, cmd: str, fail_title: str | None = None):
        def work():
            r = sh(cmd, timeout=180)

            def done():
                self.busy = False
                if r.returncode != 0 and fail_title:
                    confirm(fail_title, (r.stderr or r.stdout).strip()[-400:] or "It didn't work.", "OK")
                self.poll_(None)
            AppHelper.callAfter(done)
        self.busy = True
        threading.Thread(target=work, daemon=True).start()

    def checkNow_(self, _):
        self.run_in_background(f"cd {HERE} && .venv/bin/python solar_charger.py --dry-run --once")

    def restore_(self, _):
        if confirm("Restore original schedules?",
                   f"{car_names()} get back the charging schedules they had before Solar Charger for Rivian.",
                   "Restore"):
            self.run_in_background(f"cd {HERE} && .venv/bin/python solar_charger.py --restore",
                                   "Couldn't restore the schedules")

    def openSettings_(self, _):
        self.menu.cancelTracking()
        AppHelper.callAfter(self.showSettings)

    @objc.python_method
    def showSettings(self):
        self.settings = SettingsWindow.alloc().initWithConfig_onSave_extras_(
            dict(CFG), save_config, {"accounts": account_status(self.snap), "on_signin": open_signin})
        self.settings.show()

    def about_(self, _):
        from AppKit import (NSAttributedString, NSFontAttributeName, NSForegroundColorAttributeName,
                            NSLinkAttributeName, NSMutableAttributedString, NSMutableParagraphStyle,
                            NSParagraphStyleAttributeName)
        style = NSMutableParagraphStyle.alloc().init()
        style.setAlignment_(NSTextAlignmentCenter)
        style.setParagraphSpacing_(6)
        base = {NSFontAttributeName: NSFont.systemFontOfSize_(11),
                NSForegroundColorAttributeName: NSColor.labelColor(),
                NSParagraphStyleAttributeName: style}
        credits = NSMutableAttributedString.alloc().init()

        def add(t, link=None, muted=False):
            attrs = dict(base)
            if muted:
                attrs[NSForegroundColorAttributeName] = NSColor.secondaryLabelColor()
            if link:
                attrs[NSLinkAttributeName] = NSURL.URLWithString_(link)
            credits.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(t, attrs))
        add("Charges your Rivian from extra Tesla solar, and fills it up after sunset "
            "when the sun won't.\n")
        add("Made by ")
        add("RivianTrackr", "https://riviantrackr.com")
        add(", news and guides for Rivian owners.\n")
        add("riviantrackr.com", "https://riviantrackr.com")
        add("  ·  ")
        add("Source on GitHub", "https://github.com/RivianTrackr/rivian-solar-charger")
        add("\n")
        add("Unofficial. Not affiliated with Rivian or Tesla.", muted=True)

        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_("sun.max.fill", "Solar Charger for Rivian")
        if icon is not None:
            cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(64, 0.0)
            pal = NSImageSymbolConfiguration.configurationWithPaletteColors_([NSColor.systemOrangeColor()])
            icon = icon.imageWithSymbolConfiguration_(cfg.configurationByApplyingConfiguration_(pal))
        opts = {"ApplicationName": "Solar Charger for Rivian", "ApplicationVersion": __version__, "Version": "",
                "Copyright": "© 2026 RivianTrackr. MIT License.", "Credits": credits}
        if icon is not None:
            opts["ApplicationIcon"] = icon
        app = NSApplication.sharedApplication()
        app.activateIgnoringOtherApps_(True)
        app.orderFrontStandardAboutPanelWithOptions_(opts)

    def showLog_(self, _):
        if not REMOTE:
            path = LOG if os.path.exists(LOG) else HERE
            NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(path))
            return
        r = sh(f"tail -n 500 {LOG}")
        local = os.path.expanduser(f"~/Library/Logs/solar-charger-{REMOTE}.log")
        with open(local, "w") as f:
            f.write(r.stdout or "No log yet.\n")
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(local))


if __name__ == "__main__":
    import sys
    if "--remote" in sys.argv:
        REMOTE = sys.argv[sys.argv.index("--remote") + 1]
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    controller = Controller.alloc().init()
    AppHelper.runEventLoop()
