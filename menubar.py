"""Solar Charger for Rivian menu bar extra: a popover with the sky, the cars and the energy.

Shows what the service is doing, live energy and car readings, and lets you turn the
service on or off, open Settings and the log, or put the cars' original charging
schedules back. The popover is popover.html in a web view; view() builds what it shows.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import threading
from datetime import datetime, timedelta

import objc
from AppKit import (
    NSAlert, NSAlertFirstButtonReturn, NSApplication, NSApplicationActivationPolicyAccessory,
    NSBitmapImageFileTypePNG, NSBitmapImageRep, NSColor, NSFont, NSImage, NSImageSymbolConfiguration,
    NSPopover, NSStatusBar, NSTextAlignmentCenter, NSVariableStatusItemLength,
    NSViewController, NSWorkspace,
)
from Foundation import NSURL, NSMakeRect, NSMakeSize, NSObject, NSTimer
from PyObjCTools import AppHelper
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

from settings import SettingsWindow
from updater import is_newer
from version import __version__

HERE = os.path.dirname(os.path.abspath(__file__))
LABEL = "local.solar-charger"  # agents.SERVICE
STATUS = os.path.join(HERE, "status.json")
LOG = os.path.join(HERE, "logs", "solar-charger.log")
# A second Mac that only shows the menu has no config.json of its own: the example will do
CFG = json.load(open(os.path.join(HERE, "config.json" if os.path.exists(os.path.join(HERE, "config.json"))
                                  else "config.example.json")))
POPOVER = os.path.join(HERE, "popover.html")
ICON = os.path.join(HERE, "assets", "icon.png")
WIDTH = 380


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
           f"echo @@@; ls -a {HERE}/.secrets 2>/dev/null; echo @@@; cat {HERE}/update.json 2>/dev/null")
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
    return {"reachable": True, "on": parts[0].strip() == "ON", "status": load(1), "files": files,
            "update": load(4).get("available")}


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
    r = sh(f"cd {HERE} && umask 077 && echo {data} | base64 -D > config.json.tmp && mv config.json.tmp config.json")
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


def summary(s: dict, on: bool, reachable: bool = True, now: datetime | None = None) -> str:
    """One plain sentence on what's happening."""
    now = now or datetime.now()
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
    if grid_start_text(s):
        return f"Grid charging starts at {grid_start_text(s)}"
    if "limits" in reason:
        return "Both cars are charged" if len(cars) != 1 else f"{cars[0]['name']} is charged"
    if "no car plugged in" in reason:
        return "No car plugged in"
    if reason and s.get("grid", "UP") == "UP" and not is_day(s, now):
        top_up = top_up_start(s, now)
        return f"Low car charges at {top_up}" if top_up else "Waiting for the sun"
    if "fell to" in reason:
        return f"Paused, Powerwalls below {CFG['pw_stop_percent']}%"
    if "too low" in reason:
        return "Paused, not enough extra solar"
    if re.search(r"waiting \(\d/\d\)", reason):
        return "Extra solar found, starting soon"
    if "Powerwalls" in reason:
        return f"Waiting for Powerwalls to reach {start_level(s, now)}%"
    return "Waiting for extra solar" if reason else "Starting…"


def grid_start_text(s: dict) -> str | None:
    """"11:00 PM" while charging from the grid waits for the start time in Settings."""
    m = re.search(r"waiting for (\d\d:\d\d) to charge", s.get("reason") or "")
    return clock(datetime.strptime(m[1], "%H:%M")) if m else None


def top_up_start(s: dict, now: datetime) -> str | None:
    """"12:00 AM" when a plugged-in car is low enough for tonight's top-up, which hasn't started yet."""
    b, w, hm = CFG.get("backup") or {}, weather_cfg(), now.strftime("%H:%M")
    if not b.get("enabled") or (w["enabled"] and s.get("sun") and w["charge_when_no_sun"]):
        return None
    if not any(c.get("plugged") and c["battery"] < min(b["floor_percent"], c.get("limit") or 100)
               for c in s.get("cars") or []):
        return None
    evening = now.hour >= 12
    if hm < b["start"] or (evening and b["start"] < "12:00"):
        return clock(datetime.strptime(b["start"], "%H:%M"))
    return None


def car_names() -> str:
    names = [v["name"] for v in CFG.get("vehicles", [])] or ["Your cars"]
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def weather_cfg() -> dict:
    return {"enabled": False, "sunny_hours": 4, "sunny_start_percent": 70,
            "charge_when_no_sun": True, "grid_not_powerwalls": True, "refresh_minutes": 60, **(CFG.get("weather") or {})}


def start_level(s: dict, now: datetime) -> int:
    """The Powerwall level that starts charging (lower on a sunny day). After sunset, tomorrow's."""
    w, sun = weather_cfg(), s.get("sun")
    hours = "sun_tomorrow_h" if sun and now.strftime("%H:%M") >= (sun.get("sunset") or "17:00") else "sun_left_today_h"
    if w["enabled"] and sun and (sun.get(hours) or 0) >= w["sunny_hours"]:
        return min(CFG["pw_start_percent"], w["sunny_start_percent"])
    return CFG["pw_start_percent"]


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


def watts(w: float) -> str:
    return f"{w / 1000:.1f} kW" if abs(w) >= 1000 else f"{w:.0f} W"


# ---------- what the popover shows ----------
def clock(t: datetime) -> str:
    return t.strftime("%-I:%M %p")


def hour_name(h: int) -> str:
    h %= 24
    return "noon" if h == 12 else "midnight" if h == 0 else f"{h % 12} {'AM' if h < 12 else 'PM'}"


def best_window(mins: list[int], a: int, b: int) -> str | None:
    """The sunniest three hours between hours a and b, as "11 AM to 2 PM"."""
    if b - a < 3 or not any(mins[a:b + 1]):
        return None
    start = max(range(a, b - 1), key=lambda h: sum(mins[h:h + 3]))
    return f"{hour_name(start)} to {hour_name(start + 3)}"


def is_day(s: dict, now: datetime) -> bool:
    sun = s.get("sun") or {}
    hm = now.strftime("%H:%M")
    return (sun.get("sunrise") or "07:00") <= hm < (sun.get("sunset") or "17:00")


def view(snap: dict, busy: bool = False, now: datetime | None = None) -> dict:
    """Everything the popover shows, as plain data for popover.html's render()."""
    now = now or datetime.now()
    on, s, reach = snap["on"], snap.get("status") or {}, snap["reachable"]
    live = reach and "solar_w" in s
    mode = s.get("mode") if on else "idle"
    wpa, mpk = CFG.get("watts_per_amp", 250), CFG.get("miles_per_kwh", 2.5)
    cars = s.get("cars") or []
    charging = [c for c in cars if c.get("charging")]
    day = is_day(s, now)
    car_kw = watts((s.get("amps") or 0) * wpa * max(1, len(charging)))
    accounts = account_status(snap) if reach else {}
    expired = next((k for k, v in accounts.items() if v != "Signed in"), None)

    subtitle = summary(s, on, reach, now)
    if reach and s.get("checked_at") and stale(s["checked_at"], 600):
        subtitle += f" · {updated_text(s['checked_at']).lower()}"
    dot = ("red" if not reach or s.get("error") or expired else "green" if mode == "solar"
           else "gold" if mode == "backup" else "gray")

    # The sky card: one pill for what's happening, then each car.
    pill, note, action = None, None, None
    if not reach:
        pill = {"tone": "gray", "icon": "wifi.exclamationmark", "text": f"Can't reach {REMOTE}"}
    elif expired:
        word = "expired" if accounts[expired] == "Sign-in expired" else "needed"
        pill = {"tone": "red", "icon": "exclamationmark.triangle.fill", "text": f"{expired.title()} sign-in {word}"}
        action = {"text": "Sign in again" if word == "expired" else "Sign in", "msg": f"signin:{expired}"}
    elif s.get("error"):
        pill = {"tone": "red", "icon": "exclamationmark.triangle.fill", "text": "Can't read the Tesla system"}
    elif not on:
        pill = {"tone": "gray", "icon": "power", "text": "Off, cars use their own schedules"}
    elif s.get("grid", "UP") != "UP":
        pill = {"tone": "gold", "icon": "bolt.slash.fill", "text": "Grid outage, charging paused"}
    elif mode == "solar":
        pill = {"tone": "green", "icon": "sun.max.fill", "text": f"{car_kw} from the sun"}
    elif mode == "backup":
        pill = {"tone": "gold", "icon": "bolt.fill", "text": f"{car_kw} from the grid"}
    elif live and "Waiting for Powerwalls" in subtitle:
        note = f"Powerwalls are at {s['powerwall']:.0f}%. Charging starts at {start_level(s, now)}%."
    elif live and "Waiting for the sun" in subtitle:
        note = (f"Charging starts {'today' if now.hour < 12 else 'tomorrow'} once the Powerwalls are at "
                f"{start_level(s, now)}% and there's extra solar.")

    if pill and (pill["tone"] == "red" or pill["icon"] == "bolt.slash.fill"):
        subtitle = pill["text"]  # an outage or sign-in problem says so up top, not the raw error
    rows = []
    for c in cars:
        pct, limit = c["battery"], c.get("limit") or 100
        plugged = c.get("plugged", c.get("charging"))
        row = {"name": c["name"], "pct": pct, "limit": limit, "tone": "gray", "tag": None, "dim": False}
        if c.get("away"):
            row["meta"] = "Charging away from home" if c.get("charging_away") else "Away from home"
            row["dim"] = True
        elif c.get("charging"):
            row["tone"] = "green" if mode == "solar" else "gold"
            row["meta"] = f"Charging to {limit:.0f}%"
            rate = c.get("pct_per_h")
            if rate and rate > 0 and limit > pct:
                done = now + timedelta(hours=(limit - pct) / rate)
                if done - now < timedelta(hours=16):
                    row["meta"] += f", done around {clock(done)}"
            if not on:
                row["meta"] = "Charging on its own schedule"
        elif plugged and (c.get("state") == "charging_complete" or pct >= limit - 0.5):
            row["meta"] = f"Charged to {limit:.0f}%"
        elif plugged and charging:
            row["tag"] = "Next up"
            row["meta"] = f"Plugged in, starts when {charging[0]['name']} is done"
        elif plugged and on and grid_start_text(s):
            row["meta"] = f"Plugged in, starts at {grid_start_text(s)}"
        elif plugged:
            row["meta"] = "Plugged in, waiting for extra solar" if on and day else "Plugged in"
        else:
            row["meta"] = "At its limit, not plugged in" if pct >= limit - 0.5 else "Not plugged in"
            row["dim"] = True
        rows.append(row)
    for v in CFG.get("vehicles", []):
        if not v.get("enabled", True):
            rows.append({"name": v["name"], "pct": None, "meta": "Uses Rivian's own schedule", "dim": True})
    if live and not rows:
        note = note or "No car is set to charge from solar. Turn one on in Settings."

    tiles = []
    if live:
        solar, home, grid, pw = s["solar_w"], s["home_w"], s["grid_w"], s["powerwall"]
        battery = ("battery.100percent" if pw >= 88 else "battery.75percent" if pw >= 63
                   else "battery.50percent" if pw >= 38 else "battery.25percent")
        tiles = [
            {"icon": "sun.max.fill", "label": "Solar", "value": watts(solar),
             "note": (f"{car_kw} to car" if mode == "solar" and charging else
                      ("Sun's down" if not day else "No sun right now") if solar < 50 else "")},
            {"icon": battery, "label": "Powerwalls", "value": f"{pw:.0f}%",
             "note": "Kept for home" if s.get("hold") else "Full" if pw >= 99 else ""},
            {"icon": "house.fill", "label": "Home", "value": watts(home),
             "note": f"Grid {watts(grid)}" if grid >= 50 else f"{watts(-grid)} extra" if grid <= -50 else ""},
        ]

    sun_card, mins = None, None
    sun, w = s.get("sun"), weather_cfg()
    if live and on and sun and w["enabled"]:
        a = int((sun.get("sunrise") or "07")[:2])
        b = int((sun.get("sunset") or "17")[:2])
        if sun.get("sun_left_today_h", 0) >= 0.5:
            mins = sun.get("hourly_today")
            sun_card = {"title": "Rest of today", "meta": f"{sun['sun_left_today_h']:.0f} h of sun left"}
            cut = now.hour
        elif sun.get("sun_tomorrow_h") is not None:
            mins = sun.get("hourly_tomorrow")
            t = sun["sun_tomorrow_h"]
            best = best_window(mins, a, b) if mins and t >= 0.5 else None
            sun_card = {"title": "Tomorrow",
                        "meta": ("No sun expected" if t < 0.5 else f"{t:.0f} h of sun") + (f", best {best}" if best else "")}
            cut = -1
        # At night with two cars, the chart only makes the popover taller, so keep just the line.
        if sun_card and mins and (day or len(rows) < 2):
            sun_card["bars"] = [{"h": mins[h] / 60, "past": h < cut} for h in range(a, b + 1)]
            sun_card["labels"] = [hour_name(a), "noon", hour_name(b + 1)]

    today = []
    t = s.get("today") or {}
    if live and on and t.get("day") == now.strftime("%Y-%m-%d"):
        def miles(kwh, free):
            m = kwh * mpk
            return f"About {m:.0f} {'free ' if free else ''}miles" if m >= 1 else None
        today = [{"label": "From the sun today", "value": f"{t.get('solar_kwh', 0):.1f} kWh",
                  "fun": miles(t.get("solar_kwh", 0), True)},
                 {"label": "From the grid today", "value": f"{t.get('grid_kwh', 0):.1f} kWh",
                  "fun": miles(t.get("grid_kwh", 0), False)}]

    return {"on": on, "reachable": reach, "busy": busy, "can_toggle": reach and not busy,
            "subtitle": subtitle, "dot": dot,
            "hero": {"sky": "day" if day else "night", "pill": pill, "note": note, "action": action, "cars": rows},
            "tiles": tiles, "sun": sun_card, "today": today, "update": snap.get("update")}


ICON_NAMES = ["sun.max.fill", "bolt.fill", "bolt.slash.fill", "house.fill", "battery.100percent",
              "battery.75percent", "battery.50percent", "battery.25percent", "gearshape",
              "power", "wifi.exclamationmark", "exclamationmark.triangle.fill"]


def icon_masks() -> dict:
    """SF Symbols as PNG data URLs, used as CSS masks so they take the text color."""
    out = {}
    for n in ICON_NAMES:
        img = symbol(n, 28)
        if img is None:
            continue
        rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
        png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, None)
        out[n] = "data:image/png;base64," + base64.b64encode(bytes(png)).decode()
    return out


# ---------- AppKit helpers ----------
def symbol(name: str, size: float = 15) -> NSImage | None:
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Solar Charger for Rivian")
    if img is None:
        return None
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.0)
    img = img.imageWithSymbolConfiguration_(cfg)
    img.setTemplate_(True)
    return img


def alert() -> NSAlert:
    """An alert with the app's icon. Without one it shows the Python launcher's rocket."""
    a = NSAlert.alloc().init()
    icon = NSImage.alloc().initWithContentsOfFile_(ICON)
    if icon is not None:
        a.setIcon_(icon)
    return a


def notes_text(md: str):
    """Changelog text (headings, "- " lines and **bold**) in the system font."""
    from AppKit import (NSColor, NSFontAttributeName, NSForegroundColorAttributeName,
                        NSMutableAttributedString, NSMutableParagraphStyle, NSParagraphStyleAttributeName)
    size, out = NSFont.smallSystemFontSize() + 1, NSMutableAttributedString.alloc().init()
    regular, bold = NSFont.systemFontOfSize_(size), NSFont.boldSystemFontOfSize_(size)

    def add(text: str, font, style):
        out.appendAttributedString_(NSMutableAttributedString.alloc().initWithString_attributes_(
            text, {NSFontAttributeName: font, NSForegroundColorAttributeName: NSColor.labelColor(),
                   NSParagraphStyleAttributeName: style}))

    lines = [x for x in md.splitlines() if x.strip()]
    if sum(x.startswith("## ") for x in lines) == 1:  # one version: the title already names it
        lines = [x for x in lines if not x.startswith("## ")]
    for i, line in enumerate(lines):
        style = NSMutableParagraphStyle.alloc().init()
        head = re.match(r"#+ ", line)
        if head:
            style.setParagraphSpacingBefore_(10 if i else 0)
            style.setParagraphSpacing_(3)
            line = line[head.end():]
        elif line.startswith("- "):
            style.setHeadIndent_(12)
            style.setParagraphSpacing_(4)
            style.setTabStops_([])
            style.setDefaultTabInterval_(12)
            line = "•\t" + line[2:]
        for j, part in enumerate(line.split("**")):
            if part:
                add(part, bold if head or j % 2 else regular, style)
        add("\n" if i < len(lines) - 1 else "", regular, style)
    return out


def add_notes(a: NSAlert, md: str | None) -> None:
    """Put release notes in the alert, scrolling when they're long."""
    if not md:
        return
    from AppKit import NSScrollView, NSTextView
    width = 400
    tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    tv.setEditable_(False)
    tv.setDrawsBackground_(False)
    tv.setTextContainerInset_(NSMakeSize(4, 6))
    tv.textStorage().setAttributedString_(notes_text(md))
    tv.layoutManager().ensureLayoutForTextContainer_(tv.textContainer())
    height = tv.layoutManager().usedRectForTextContainer_(tv.textContainer()).size.height + 12
    tv.setFrameSize_(NSMakeSize(width, height))
    box = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, width, min(height, 260)))
    box.setHasVerticalScroller_(height > 260)
    box.setDrawsBackground_(False)
    box.setDocumentView_(tv)
    a.setAccessoryView_(box)


def inform(title: str, text: str, notes: str | None = None) -> None:
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    a = alert()
    a.setMessageText_(title)
    a.setInformativeText_(text)
    add_notes(a, notes)
    a.runModal()


def confirm(title: str, text: str, ok: str, notes: str | None = None) -> bool:
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    a = alert()
    a.setMessageText_(title)
    a.setInformativeText_(text)
    add_notes(a, notes)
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
        self.loaded = False
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        btn = self.item.button()
        btn.setTarget_(self)
        btn.setAction_("togglePopover:")

        conf = WKWebViewConfiguration.alloc().init()
        ucc = WKUserContentController.alloc().init()
        ucc.addScriptMessageHandler_name_(self, "app")
        conf.setUserContentController_(ucc)
        self.web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, WIDTH, 480), conf)
        self.web.setValue_forKey_(False, "drawsBackground")  # let the popover's glass show through
        self.web.setNavigationDelegate_(self)
        self.web.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(POPOVER),
                                                      NSURL.fileURLWithPath_(HERE))
        vc = NSViewController.alloc().init()
        vc.setView_(self.web)
        self.popover = NSPopover.alloc().init()
        self.popover.setContentViewController_(vc)
        self.popover.setContentSize_(NSMakeSize(WIDTH, 480))
        self.popover.setBehavior_(1)  # transient: closes on a click outside
        self.popover.setAnimates_(True)

        self.drawIcon()
        self.poll_(None)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            30, self, "poll:", None, True)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            10, self, "pollIfOpen:", None, True)
        return self

    # fetch state off the main thread, then redraw
    def pollIfOpen_(self, _):
        if self.popover.isShown():
            self.poll_(None)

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
                self.render()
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

    # the popover
    @objc.python_method
    def render(self):
        if not self.loaded:
            return
        js = f"render({json.dumps(view(self.snap, self.busy))})"
        self.web.evaluateJavaScript_completionHandler_(js, None)

    def webView_didFinishNavigation_(self, web, nav):
        web.evaluateJavaScript_completionHandler_(f"setIcons({json.dumps(icon_masks())})", None)
        self.loaded = True
        self.render()

    def togglePopover_(self, sender):
        if self.popover.isShown():
            self.popover.performClose_(None)
            return
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        btn = self.item.button()
        self.popover.showRelativeToRect_ofView_preferredEdge_(btn.bounds(), btn, 1)  # below the icon
        self.render()
        self.poll_(None)
        s = self.snap["status"]
        # While the service is off nothing refreshes the numbers, so opening the
        # popover runs a quick read-only check when they're over 5 minutes old.
        if self.snap["reachable"] and not self.snap["on"] and not self.busy and stale(s.get("checked_at"), 300):
            self.run_in_background(f"cd {HERE} && .venv/bin/python solar_charger.py --dry-run --once")

    def userContentController_didReceiveScriptMessage_(self, ucc, message):
        body = message.body()
        msg = str(body["msg"])
        if msg.startswith("height:"):
            h = min(int(msg[7:]), 760)
            self.popover.setContentSize_(NSMakeSize(WIDTH, h))
            return
        self.popover.performClose_(None)
        if msg == "toggle":
            AppHelper.callAfter(self.toggle_, None)
        elif msg == "settings":
            AppHelper.callAfter(self.showSettings)
        elif msg == "update":
            AppHelper.callAfter(self.check_updates)
        elif msg == "about":
            AppHelper.callAfter(self.about_, None)
        elif msg.startswith("signin:"):
            open_signin(msg[7:])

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
        self.render()
        threading.Thread(target=work, daemon=True).start()

    def restore_(self, _):
        if confirm("Restore original schedules?",
                   f"{car_names()} get back the charging schedules they had before Solar Charger for Rivian.",
                   "Restore"):
            self.run_in_background(f"cd {HERE} && .venv/bin/python solar_charger.py --restore",
                                   "Couldn't restore the schedules")

    @objc.python_method
    def check_updates(self):
        """Ask the service's Mac for a newer release and install it there."""
        def work():
            r = sh(f"cd {HERE} && .venv/bin/python updater.py --notes", timeout=40)

            def done():
                try:
                    u = json.loads(r.stdout)
                    have, new = u["installed"], u["latest"]
                except (ValueError, KeyError, TypeError):
                    out = (r.stdout or r.stderr).strip()
                    inform("Couldn't check for updates", out[-300:] or "No answer from GitHub.")
                    return
                if not is_newer(new, have):
                    inform("You're up to date", f"Version {have} is the latest.")
                elif confirm(f"Version {new} is available", f"You have {have}. Installing restarts "
                             "Solar Charger, which takes a few seconds.", "Install", u.get("notes")):
                    self.run_in_background(f"cd {HERE} && .venv/bin/python updater.py --now",
                                           "Couldn't install the update")
            AppHelper.callAfter(done)
        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def whats_new(self):
        def work():
            r = sh(f"cd {HERE} && .venv/bin/python updater.py --whats-new", timeout=20)

            def done():
                try:
                    u = json.loads(r.stdout)
                    inform(f"What's new in {u['installed']}", "", u["notes"])
                except (ValueError, KeyError, TypeError):
                    inform("Couldn't open the release notes", (r.stderr or "No answer.").strip()[-300:])
            AppHelper.callAfter(done)
        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def showSettings(self):
        self.settings = SettingsWindow.alloc().initWithConfig_onSave_extras_(
            dict(CFG), save_config, {"accounts": account_status(self.snap), "on_signin": open_signin,
                                     "service_on": self.snap["on"], "on_log": lambda: self.showLog_(None),
                                     "on_restore": lambda: self.restore_(None),
                                     "on_update": self.check_updates,
                                     "on_whats_new": self.whats_new, "version": __version__})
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

        icon = NSImage.alloc().initWithContentsOfFile_(ICON)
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
    if os.path.exists(ICON):  # alerts and the About window show it
        app.setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(ICON))
    controller = Controller.alloc().init()
    AppHelper.runEventLoop()
