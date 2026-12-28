"""Charge the Rivians from excess Tesla solar by steering their charging schedules.

Every minute: read solar, home load and Powerwall level from Tesla's cloud, read
each car's charging state from Rivian, decide (logic.decide), then for each car:
  in the decision's targets -> a schedule window covering now, at the chosen amps
  otherwise                 -> a 1-minute window kept 2 hours ahead, so it waits
  on exit, before this Mac sleeps, on a sign-in problem, or when Tesla can't be read for a while
                            -> every car's original schedule goes back
There is one Wall Charger, so only the car plugged into it draws power.

Usage:
  python solar_charger.py               run (normally from launchd)
  python solar_charger.py --dry-run     log decisions, change nothing on the cars
  python solar_charger.py --once        one check, then exit (add --dry-run to stay read-only)
  python solar_charger.py --restore     put the original schedules back and exit
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import logging.handlers
import math
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime

import power
import weather
from logic import Car, Decision, Reading, State, decide, in_window

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS = os.path.join(HERE, ".secrets")
PW_HOLD_FILE = os.path.join(SECRETS, "powerwall_hold.json")
PW_OWN_FILE = os.path.join(SECRETS, "powerwall_own.json")
HOME_FILE = os.path.join(SECRETS, "home.json")
STATE_FILE = os.path.join(HERE, "state.json")
STATUS_FILE = os.path.join(HERE, "status.json")
CONFIG_FILE = os.path.join(HERE, "config.json")
os.environ.setdefault("PW_AUTH_PATH", SECRETS)

import pypowerwall  # noqa: E402
from rivian import Rivian, parallax  # noqa: E402
from rivian.exceptions import (  # noqa: E402
    RivianExpiredTokenError, RivianUnauthenticated, RivianApiRateLimitError)

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
CAR_PROPS = {"chargerState", "chargerStatus", "batteryLevel", "batteryLimit", "gnssLocation"}
CABLE_TOPIC = "charging.session.status"
CABLE_MAX_AGE_S = 900
PW_SETTLE_S = 3600     # Tesla's cloud can show the old Powerwall settings for a while after a change
HOME_RADIUS_M = 1000   # wide, because an address can land a few hundred meters from the charger
log = logging.getLogger("solar-charger")


def backup_file(vid: str) -> str:
    return os.path.join(SECRETS, f"original_schedule_{vid}.json")


PRIVATE = [(re.compile(p, re.I), sub) for p, sub in (
    (r"""((?:latitude|longitude)["']?\s*[:=]\s*)-?\d+(?:\.\d+)?""", r"\1(hidden)"),
    (r"""(["']din["']\s*:\s*)["'][^"']*["']""", r'\1"(hidden)"'),
    (r"\b\d{7}-\d{2}-\w--\w+", "(hidden)"),
    (r"(energy_sites/)\d+", r"\1(hidden)"),
    (r"[\w.+-]+@[\w-]+\.[\w.]+", "(hidden)"))]


def redact(text: str) -> str:
    """Logs get pasted into bug reports, so no home location, serial numbers or emails."""
    for pattern, sub in PRIVATE:
        text = pattern.sub(sub, text)
    return text


class PrivateFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging() -> None:
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    fmt = PrivateFormatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(
        os.path.join(HERE, "logs", "solar-charger.log"), maxBytes=2_000_000, backupCount=5)
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if sys.stderr.isatty():  # under launchd stderr is a file that never rotates
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)
    log.setLevel(logging.INFO)
    logging.getLogger("pypowerwall").setLevel(logging.WARNING)


def lock_down() -> None:
    """Keep config, status and sign-ins readable by this user only. pypowerwall rewrites its
    token file with group read, so this runs at every check."""
    secrets = os.path.join(HERE, ".secrets")
    paths = [CONFIG_FILE, STATUS_FILE, secrets]
    if os.path.isdir(secrets):
        paths += [os.path.join(secrets, n) for n in os.listdir(secrets)]
    for p in paths:
        try:
            want = 0o700 if os.path.isdir(p) else 0o600
            if os.stat(p).st_mode & 0o777 != want:
                os.chmod(p, want)
        except OSError:
            pass


def write_private(path: str, data) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)


class Charger:
    def __init__(self, cfg: dict, dry_run: bool):
        self.cfg = cfg
        self.dry = dry_run
        self.vehicles = cfg["vehicles"]               # [{"id", "name", "enabled"}]
        self.cfg_mtime = os.path.getmtime(CONFIG_FILE)
        self.state = State()
        self.written: dict[str, dict] = {}            # per car id: last schedule sent
        self.cars: dict[str, dict] = {}               # per car id: latest reading
        self.cars_read_at = 0.0
        self.cables: dict[str, tuple] = {}            # per car id: (connectionState, when it arrived)
        self.cable_stops: dict[str, object] = {}      # per car id: ends its cable subscription
        self.tesla_ok_at = time.time()
        self.fallen_back = False
        self.original: dict[str, list] = {}
        self.today = {"day": "", "solar_kwh": 0.0, "grid_kwh": 0.0}
        self.restored: dict[str, list] = {}           # per car id: what the last restore left on the car
        self.tally_at = 0.0
        self.rate0: dict[str, tuple] = {}   # per car name: (time, battery) when charging started
        self.home_known = False             # Tesla answered where home is (or that it doesn't say)
        self.lock: asyncio.Lock | None = None  # one check or fallback at a time
        self.asleep = False                 # from just before the Mac sleeps until it's awake again
        self.awake_ticks = 0
        self.resumed = False
        self.caffeinate: subprocess.Popen | None = None
        self.sun: dict | None = None
        self.sun_data: dict | None = None   # raw forecast, re-summarized every check
        self.sun_at = 0.0
        self.load_state()
        email = open(os.path.join(SECRETS, "tesla_email")).read().strip()
        self.pw = pypowerwall.Powerwall(host="", email=email, cloudmode=True, authpath=SECRETS,
                                        pwcacheexpire=0)
        self.rivian = Rivian(**json.load(open(os.path.join(SECRETS, "rivian.json"))))

    @property
    def active(self) -> list[dict]:
        return [v for v in self.vehicles if v.get("enabled", True)]

    def reload_config(self) -> None:
        """Settings saved from the menu bar take effect at the next check, no restart."""
        try:
            m = os.path.getmtime(CONFIG_FILE)
            if m == self.cfg_mtime:
                return
            cfg = json.load(open(CONFIG_FILE))
            self.cfg, self.vehicles, self.cfg_mtime = cfg, cfg["vehicles"], m
            log.info("settings changed, reloaded config.json")
        except (OSError, ValueError, KeyError) as e:
            log.warning("kept the old settings, config.json unreadable: %s", e)

    # ---------- persistence ----------
    def load_state(self) -> None:
        if os.path.exists(STATE_FILE):
            try:
                d = json.load(open(STATE_FILE))
                self.state = State(**d.get("state", {}))
                w = d.get("written") or {}
                self.written = w if all(isinstance(v, dict) for v in w.values()) else {}
                self.today.update(d.get("today") or {})
                self.restored = d.get("restored") or {}
            except Exception as e:  # a bad state file should never stop the service
                log.warning("ignoring state.json: %s", e)

    def save_state(self) -> None:
        if not self.dry:
            write_private(STATE_FILE, {"state": vars(self.state), "written": self.written,
                                        "today": self.today, "restored": self.restored})

    def write_status(self, **kw) -> None:
        """Latest check, for the menu bar app. Written in dry runs too."""
        kw.update(checked_at=datetime.now().isoformat(timespec="seconds"), dry_run=self.dry,
                  fallen_back=self.fallen_back)
        try:
            tmp = STATUS_FILE + ".tmp"
            write_private(tmp, kw)
            os.replace(tmp, STATUS_FILE)
        except OSError as e:
            log.warning("could not write status: %s", e)

    # ---------- Rivian ----------
    async def ensure_backups(self) -> None:
        for v in self.vehicles:
            path = backup_file(v["id"])
            have = os.path.exists(path)
            if have:
                self.original[v["id"]] = json.load(open(path))
            # After a clean stop the car holds what the restore sent. If it holds something else
            # now, the schedule was changed in the Rivian app, so save that one instead.
            left = self.restored.get(v["id"])
            if have and (left is None or (self.written.get(v["id"]) or {}).get("kind") not in (None, "original")):
                continue
            data = await (await self.rivian.get_charging_schedules(v["id"])).json()
            orig = data["data"]["getVehicle"]["chargingSchedules"]
            if have and sched_key(orig) == sched_key(left):
                continue
            self.original[v["id"]] = orig
            self.restored.pop(v["id"], None)
            if not self.dry:
                write_private(path, orig)
            log.info("%s %s's schedule: %s", "saved the changed" if have else "backed up",
                     v["name"], json.dumps(orig))

    async def read_home(self) -> None:
        """Where the Tesla system is. The home in Settings can be just the city, which is fine for
        the forecast but too far off for a charging schedule or for telling home from away."""
        try:
            r = (await asyncio.to_thread(self.pw.client.get_site_config) or {}).get("response")
        except Exception as e:
            log.warning("couldn't read the home location from Tesla: %s", e)
            return
        if not r:
            return
        self.home_known = True
        g = r.get("geolocation") or {}
        if g.get("latitude") and g.get("longitude"):
            write_private(HOME_FILE, {"latitude": g["latitude"], "longitude": g["longitude"]})

    def home(self, vid: str) -> dict:
        points = home_points(self.original.get(vid), self.cfg)
        gps = (self.cars.get(vid) or {}).get("gps")
        return next((p for p in points if gps and meters(p, gps) < HOME_RADIUS_M), points[0])

    def at_home(self, vid: str) -> bool:
        """False only when the car's GPS is clearly somewhere else."""
        gps = (self.cars.get(vid) or {}).get("gps")
        points = home_points(self.original.get(vid), self.cfg)
        if not gps or len(points) < 2:  # with only the home in Settings, there's nothing exact to compare
            return True
        return any(meters(p, gps) < HOME_RADIUS_M for p in points)

    async def send(self, v: dict, schedules: list, why: str) -> bool:
        if self.dry:
            log.info("DRY RUN, would send %s (%s): %s", v["name"], why, json.dumps(schedules))
            return True
        resp = await (await self.rivian.set_charging_schedules(v["id"], schedules)).json()
        ok = bool(((resp.get("data") or {}).get("setChargingSchedules") or {}).get("success"))
        log.info("sent %s schedule (%s): %s", v["name"], why, "ok" if ok else json.dumps(resp))
        return ok

    async def send_original(self, v: dict, why: str) -> bool:
        """Put back the car's own schedules. Rivian rejected an R1S's three saved entries
        as one list, so if the full list fails, try simpler versions of it."""
        orig = self.original[v["id"]]
        # A car keeps the amps of the last switched-on schedule it got (an R1S stayed at 8 A
        # after the service stopped), so first send an all-day window at the saved amps to reset them.
        # When every saved schedule is switched off ("charge any time"), that window is the
        # same thing and the restore ends there.
        amps = max((e.get("amperage") or 0 for e in orig), default=0) or self.cfg["max_amps"]
        reset_to = self.window(v["id"], 0, 1440, amps)
        reset = await self.send(v, reset_to, f"{why}, reset to {amps} A")
        if reset and orig and not any(e.get("enabled") for e in orig):
            self.restored[v["id"]] = reset_to
            return True
        for i, sched in enumerate(original_variants(orig)):
            if await self.send(v, sched, why if i == 0 else f"{why}, simpler version {i}"):
                self.restored[v["id"]] = sched
                return True
        return False

    def window(self, vid: str, start_min: int, duration: int, amps: int) -> list:
        return [{"weekDays": DAYS, "startTime": start_min % 1440, "duration": duration,
                 "location": self.home(vid), "amperage": int(amps), "enabled": True}]

    async def read_cars(self, force: bool) -> None:
        if not force and time.time() - self.cars_read_at < self.cfg["rivian_idle_poll_s"]:
            return
        for v in self.active:
            data = await (await self.rivian.get_vehicle_state(v["id"], set(CAR_PROPS))).json()
            vs = (data.get("data") or {}).get("vehicleState") or {}
            val = lambda k: (vs.get(k) or {}).get("value")  # noqa: E731
            gps = vs.get("gnssLocation") or {}
            cable = val("chargerStatus") or await self.stream_cable(v)
            self.cars[v["id"]] = {"state": val("chargerState") or "", "cable": cable,
                                  "battery": val("batteryLevel"), "limit": val("batteryLimit"),
                                  "gps": gps if gps.get("latitude") and gps.get("longitude") else None}
        self.cars_read_at = time.time()

    async def stream_cable(self, v: dict) -> str | None:
        """An R2 has no chargerStatus, only a connectionState on Rivian's live stream. Subscribe
        once per car: the current value comes right away, then every change. A value older than
        CABLE_MAX_AGE_S is asked for again. None when there's no recent value."""
        vid = v["id"]
        fresh = lambda: vid in self.cables and time.time() - self.cables[vid][1] < CABLE_MAX_AGE_S  # noqa: E731
        if fresh():
            return cable_status(self.cables[vid][0])

        def on_message(m: dict) -> None:
            msg = ((m.get("payload") or {}).get("data") or {}).get("parallaxMessages") or {}
            if msg.get("rvm") == CABLE_TOPIC:
                d = parallax.decode_parallax_message(msg["rvm"], msg["payload"]) or {}
                if d.get("connectionState"):
                    self.cables[vid] = (d["connectionState"], time.time())

        try:
            stop = self.cable_stops.pop(vid, None)
            if stop:
                await stop()
            stop = await self.rivian.subscribe_for_parallax_messages(vid, on_message, [CABLE_TOPIC])
            if stop:
                self.cable_stops[vid] = stop
                for _ in range(25):  # the first value takes about a second
                    if fresh():
                        return cable_status(self.cables[vid][0])
                    await asyncio.sleep(0.2)
            log.warning("no cable reading for %s", v["name"])
        except Exception as e:
            log.warning("no cable reading for %s: %r", v["name"], e)
        return None

    async def refresh_sun(self) -> None:
        w = self.cfg.get("weather") or {}
        if not w.get("enabled"):
            self.sun = None
            return
        now = datetime.now()
        new_day = self.sun and self.sun["fetched_at"][:10] != now.strftime("%Y-%m-%d")
        if new_day or time.time() - self.sun_at >= w.get("refresh_minutes", 60) * 60:
            self.sun_at = time.time()  # also on failure, so a bad forecast isn't retried every minute
            try:
                loc = self.cfg["home_location"]
                self.sun_data = await asyncio.to_thread(weather.fetch, loc["latitude"], loc["longitude"])
                self.sun_fetched = now.isoformat(timespec="seconds")
            except Exception as e:
                log.warning("no forecast (%s), using the normal levels", e)
                self.sun_data = None
        if not self.sun_data:
            self.sun = None
            return
        try:
            self.sun = weather.summarize(self.sun_data, now)
            self.sun["fetched_at"] = self.sun_fetched
        except (KeyError, ValueError, TypeError) as e:
            log.warning("forecast unreadable (%s)", e)
            self.sun = None

    def charge_rate(self, car) -> float | None:
        """Battery % per hour since this charge started, once it's measurable (10+ min, 1%+)."""
        if not car.charging:
            self.rate0.pop(car.name, None)
            return None
        t0, b0 = self.rate0.setdefault(car.name, (time.time(), car.battery))
        hours, gained = (time.time() - t0) / 3600, car.battery - b0
        return round(gained / hours, 1) if hours >= 1 / 6 and gained >= 1 else None

    def tally(self, cars: list, now: datetime) -> None:
        """Energy into the cars since the last check, estimated from the amps we set
        (about 250 W per amp) for each car that reports charging."""
        day = now.strftime("%Y-%m-%d")
        if self.today["day"] != day:
            self.today = {"day": day, "solar_kwh": 0.0, "grid_kwh": 0.0}
        t = time.time()
        dt_h = min(t - self.tally_at, 300) / 3600 if self.tally_at else 0
        self.tally_at = t
        mode, amps = self.state.mode, self.state.amps
        n = sum(1 for c in cars if c.charging)
        if mode in ("solar", "backup") and n and dt_h:
            kwh = amps * self.cfg["watts_per_amp"] * n * dt_h / 1000
            key = "solar_kwh" if mode == "solar" else "grid_kwh"
            self.today[key] = round(self.today[key] + kwh, 3)

    # ---------- one check ----------
    async def check(self) -> None:
        self.reload_config()
        now = datetime.now()
        try:
            p = await asyncio.to_thread(self.pw.power)
            pw_level = await asyncio.to_thread(self.pw.level, True)  # Tesla app scale (hides the 5% reserve)
            grid = await asyncio.to_thread(self.pw.grid_status, "string")  # UP, DOWN or SYNCING
            if p is None or pw_level is None:
                raise RuntimeError("Tesla returned no data")
            self.tesla_ok_at = time.time()
        except Exception as e:
            stale = time.time() - self.tesla_ok_at
            log.warning("Tesla read failed (%s), %.0f s since last good read", e, stale)
            alert = None
            if stale > self.cfg["fail_safe_after_s"]:
                alert = ("Can't read the Tesla system for 15 minutes. The Tesla sign-in may have "
                         "expired. Run signin.sh in the solar-charger folder.")
            self.write_status(mode=self.state.mode, amps=self.state.amps,
                              error=f"Tesla read failed: {e}", alert=alert)
            if stale > self.cfg["fail_safe_after_s"]:
                await self.fall_back("Tesla unreadable")
            return

        if not self.home_known:
            await self.read_home()
        b = self.cfg["backup"]
        busy = (p["solar"] > 200 or self.state.mode != "idle"
                or (b["enabled"] and in_window(now, b["start"], b["end"])))
        await self.read_cars(force=busy)
        cars, status_cars = [], []
        for v in self.active:
            c = self.cars.get(v["id"]) or {}
            if c.get("battery") is None:
                log.warning("no battery reading for %s, leaving it out", v["name"])
                continue
            # chargerState can keep saying "ready" for hours after the cable is pulled;
            # chargerStatus ("chrgr_sts_not_connected") follows the cable.
            cable = c.get("cable")
            plugged = (cable != "chrgr_sts_not_connected" if cable
                       else c["state"] not in ("", "charging_disconnected"))
            drawing, away = "active" in c["state"], not self.at_home(v["id"])
            car = Car(v["name"], drawing and not away, float(c["battery"]), float(c["limit"] or 100),
                      plugged and not away)
            cars.append(car)
            status_cars.append({"name": car.name, "battery": round(car.battery, 1), "limit": car.limit,
                                "charging": car.charging, "state": c["state"],
                                "plugged": car.plugged, "away": away, "charging_away": drawing and away,
                                "pct_per_h": self.charge_rate(car)})
        if not cars:
            return

        self.tally(cars, now)
        await self.refresh_sun()
        r = Reading(solar_w=p["solar"], load_w=p["load"], pw_level=pw_level, cars=cars, sun=self.sun)
        d = decide(r, self.state, self.cfg, now)
        if grid and grid != "UP":
            # Outage: the Powerwalls run the house, so no car charging until the grid is back.
            d = Decision("idle", 0, f"grid {grid.lower()}, charging paused until it's back",
                         surplus_w=d.surplus_w, state=State())
        car_txt = ", ".join(f"{c.name} {c.battery:.0f}%{' charging' if c.charging else ''}" for c in cars)
        log.info("solar %5.0f W | home %5.0f W | grid %+6.0f W | PW %5.1f%% | %s | %s",
                 p["solar"], p["load"], p["site"], pw_level, car_txt, d.reason)
        if await self.apply(d.mode, d.amps, d.targets, now):
            self.state = d.state
        hold = (grid in (None, "UP") and d.mode == "backup" and any(c.charging for c in cars)
                and (self.cfg.get("weather") or {}).get("grid_not_powerwalls", True))
        try:
            await self.hold_powerwalls(hold)
        except Exception as e:
            log.warning("Powerwall reserve change failed: %s", e)
        self.fallen_back = False
        self.save_state()
        self.write_status(
            mode=d.mode, amps=d.amps, reason=d.reason, targets=d.targets, solar_w=round(p["solar"]),
            home_w=round(p["load"]), grid_w=round(p["site"]), powerwall=round(pw_level, 1),
            surplus_w=round(d.surplus_w), cars=status_cars, sun=self.sun, today=self.today,
            grid=grid or "UP", hold=hold if self.dry else holding())

    async def apply(self, mode: str, amps: int, targets: list[str], now: datetime) -> bool:
        mins = now.hour * 60 + now.minute
        all_ok = True
        for v in self.vehicles:
            w = self.written.get(v["id"]) or {}
            if not v.get("enabled", True):
                # switched off in Settings: give it back its own schedule, once
                if w.get("kind") != "original" and v["id"] in self.original:
                    if await self.send_original(v, "turned off in Settings"):
                        self.written[v["id"]] = {"kind": "original"}
                continue
            if v["name"] in targets:
                left = (w.get("until", 0) - time.time()) / 60
                if w.get("kind") == "charge" and w.get("amps") == amps and left > 15:
                    continue
                dur = self.cfg["window_minutes"]
                if await self.send(v, self.window(v["id"], mins - 2, dur, amps), f"{mode} {amps} A"):
                    self.written[v["id"]] = {"kind": "charge", "amps": amps,
                                             "until": time.time() + (dur - 2) * 60}
                else:
                    all_ok = False
                continue
            # not charging now: keep a 1-minute window two hours ahead so the car waits
            if w.get("kind") == "idle" and w.get("until", 0) - time.time() > 30 * 60:
                continue
            if await self.send(v, self.window(v["id"], mins + 120, 1, self.cfg["max_amps"]), "wait for sun"):
                self.written[v["id"]] = {"kind": "idle", "amps": 0, "until": time.time() + 120 * 60}
            else:
                all_ok = False
        return all_ok

    # ---------- Powerwall hold ----------
    async def hold_powerwalls(self, want: bool) -> None:
        """While a car charges from the grid, keep the Powerwalls out of it: Backup-only mode
        (no discharging while the grid is up) with grid charging off (no refilling from the
        grid). Afterwards they go back to the settings they had before, see own_settings().
        A raised backup reserve alone isn't enough: a Powerwall 3 discharged below it.

        The hold file is there from the first try until the release is accepted, and has "v": 2
        only while both parts of the hold are. So a failed command is sent again at the next
        check, and one that got halfway is undone even after a restart."""
        held = None
        if os.path.exists(PW_HOLD_FILE):
            try:
                held = json.load(open(PW_HOLD_FILE))
            except ValueError:
                held = {}
        if want and not (held and held.get("v") == 2):
            if self.dry:
                log.info("DRY RUN, would hold the Powerwalls in Backup-only mode")
                return
            held = {k: v for k, v in (held or {}).items() if k != "v"}
            if not held.get("before"):
                held["before"] = await self.own_settings()
                if not held["before"]:
                    log.warning("couldn't read the Powerwalls' own settings, so they aren't held yet")
                    return
            write_private(PW_HOLD_FILE, held)
            ok = True
            if held["before"]["mode"] != "backup":
                res = await self.tell_tesla(self.pw.set_mode, "backup")
                log.info("holding the Powerwalls: Backup-only (%s)", json.dumps(res)[:200])
                ok = accepted(res)
            if held["before"]["grid_charging"]:
                res = await self.tell_tesla(self.pw.set_grid_charging, False)
                log.info("holding the Powerwalls: grid charging off (%s)", json.dumps(res)[:200])
                ok = ok and accepted(res)
            if ok:
                write_private(PW_HOLD_FILE, {**held, "v": 2})
            else:
                log.warning("Tesla didn't take the Powerwall hold, trying again at the next check")
        elif not want and held is not None:
            if self.dry:
                return
            held.pop("v", None)
            write_private(PW_HOLD_FILE, held)
            own, ok = held.get("before") or self.assumed_settings(), True
            if own["mode"] != "backup":
                res = await self.tell_tesla(self.pw.set_mode, own["mode"])
                log.info("released the Powerwalls: back to %s (%s)", own["mode"], json.dumps(res)[:200])
                ok = accepted(res)
            if own["grid_charging"]:
                res = await self.tell_tesla(self.pw.set_grid_charging, True)
                log.info("released the Powerwalls: grid charging back on (%s)", json.dumps(res)[:200])
                ok = ok and accepted(res)
            if "original" in held:  # a reserve raised by an older version
                r3 = await self.tell_tesla(self.pw.set_reserve, held["original"])
                log.info("released the Powerwalls: reserve back to %s%%", held["original"])
                ok = ok and accepted(r3)
            if ok:
                write_private(PW_OWN_FILE, {**own, "at": time.time()})
                os.remove(PW_HOLD_FILE)
            else:
                log.warning("Tesla didn't take the Powerwall release, trying again at the next check")

    def assumed_settings(self) -> dict:
        """What versions before 1.0.1 always went back to, for a hold one of them started."""
        n = self.cfg.get("powerwalls_normally") or {}
        return {"mode": n.get("mode", "self_consumption"), "grid_charging": bool(n.get("grid_charging", True))}

    async def own_settings(self) -> dict | None:
        """The owner's Powerwall mode and grid charging, read right before a hold. Tesla's cloud
        is slow to show a change, so soon after a release it's what that release put back."""
        last = read_json(PW_OWN_FILE)
        if last and time.time() - last.get("at", 0) < PW_SETTLE_S:
            return {k: last[k] for k in ("mode", "grid_charging")}
        try:
            r = (await asyncio.to_thread(self.pw.client.get_site_config, True) or {}).get("response") or {}
        except Exception as e:
            log.warning("Powerwall settings unreadable: %s", e)
            return None
        if not r.get("default_real_mode"):
            return None
        off = (r.get("components") or {}).get("disallow_charge_from_grid_with_solar_installed")
        own = {"mode": r["default_real_mode"], "grid_charging": not off}
        if own == {"mode": "backup", "grid_charging": False} and self.cfg.get("powerwalls_normally"):
            return self.assumed_settings()  # an older version's hold that Tesla still shows
        return own

    async def tell_tesla(self, command, value) -> dict | None:
        try:
            return await asyncio.to_thread(command, value)
        except Exception as e:
            return {"error": str(e)}

    async def fall_back(self, why: str) -> None:
        try:
            await self.hold_powerwalls(False)
        except Exception as e:
            log.warning("could not put the Powerwalls back: %s", e)
        if self.fallen_back or not self.original:
            return
        log.warning("falling back to the original schedules: %s", why)
        ok = True
        todo = [v for v in self.vehicles if v["id"] in self.original  # a car switched off already has its own
                and (self.written.get(v["id"]) or {}).get("kind") != "original"]
        # Written down first: if this is cut short, the next start knows it can't count on what
        # the cars hold, and the uninstaller knows to finish it.
        self.written.update({v["id"]: {"kind": "restoring"} for v in todo})
        self.save_state()
        for v in todo:
            ok &= await self.send_original(v, f"fallback: {why}")
        if ok:
            self.fallen_back = True
            self.written = {k: w for k, w in self.written.items() if w.get("kind") == "original"}
            self.state = State()
            self.save_state()

    # ---------- sleep ----------
    def keep_awake(self) -> None:
        """Keep a plugged-in Mac from sleeping (caffeinate -s does nothing on battery)."""
        want = self.cfg.get("keep_awake", True)
        running = self.caffeinate is not None and self.caffeinate.poll() is None
        if want and not running:
            self.caffeinate = subprocess.Popen(["/usr/bin/caffeinate", "-s", "-w", str(os.getpid())])
        elif not want and running:
            self.caffeinate.terminate()
            self.caffeinate.wait()

    async def before_sleep(self) -> None:
        self.asleep, self.awake_ticks = True, 0
        async with self.lock:
            await self.fall_back("this Mac is going to sleep")

    def woke(self) -> None:
        if self.asleep:
            log.info("this Mac is awake again")
            self.asleep, self.resumed, self.tesla_ok_at = False, True, time.time()

    def still_asleep(self, late_s: float) -> bool:
        """A sleeping Mac wakes in the background for a minute now and then, too short to charge.
        If it never says it's awake, ten minutes on time in a row mean it is."""
        self.awake_ticks = self.awake_ticks + 1 if late_s < 10 else 0
        if self.asleep and self.awake_ticks >= 10:
            self.woke()
        return self.asleep

    async def run(self, once: bool) -> None:
        self.lock = asyncio.Lock()
        await self.read_home()
        await self.ensure_backups()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        if not once and not self.dry:
            if not power.watch(
                    lambda: asyncio.run_coroutine_threadsafe(self.before_sleep(), loop).result(25),
                    lambda: loop.call_soon_threadsafe(self.woke)):
                log.warning("can't tell when this Mac sleeps")
        names = " and ".join(v["name"] for v in self.active) or "no cars"
        log.info("started%s for %s", " (dry run)" if self.dry else "", names)
        try:
            due = time.time()
            while not stop.is_set():
                lock_down()
                pause = self.cfg["check_every_s"]
                if not once and not self.dry:
                    self.keep_awake()
                try:
                    async with self.lock:
                        if not self.still_asleep(time.time() - due):
                            if self.resumed:  # a schedule may have changed in the Rivian app meanwhile
                                await self.ensure_backups()
                                self.resumed = False
                            await self.check()
                except (RivianUnauthenticated, RivianExpiredTokenError) as e:
                    log.error("Rivian sign-in expired (%s). Run signin.sh again.", e)
                    msg = "Rivian sign-in expired. Run signin.sh in the solar-charger folder."
                    self.write_status(mode="idle", amps=0, error=msg, alert=msg)
                    await self.fall_back("Rivian sign-in expired")
                    return
                except RivianApiRateLimitError:
                    log.warning("Rivian rate limit, waiting 5 minutes")
                    pause = 300
                except Exception as e:
                    log.exception("check failed: %s", e)
                if once:
                    break
                due = time.time() + pause
                try:
                    await asyncio.wait_for(stop.wait(), pause)
                except asyncio.TimeoutError:
                    pass
        finally:
            if not once:
                async with self.lock:
                    await self.fall_back("service stopped")
            await self.rivian.close()
            log.info("stopped")


def read_json(path: str) -> dict | None:
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return None


def meters(a: dict, b: dict) -> float:
    """Distance between two nearby points, close enough for telling home from away."""
    lat = math.radians((a["latitude"] + b["latitude"]) / 2)
    return 111_320 * math.hypot(a["latitude"] - b["latitude"],
                                (a["longitude"] - b["longitude"]) * math.cos(lat))


def home_points(orig: list | None, cfg: dict) -> list[dict]:
    """Where home may be, best first: the car's own saved schedules, the Tesla system's address,
    then the home in Settings."""
    points = [e["location"] for e in orig or [] if e.get("location")]
    tesla = read_json(HOME_FILE)
    return points + ([tesla] if tesla else []) + [cfg["home_location"]]


def accepted(res) -> bool:
    """Whether Tesla took a command. When it didn't, pypowerwall gives None, {"error": ...}
    or a result of BatteryNotFound."""
    return isinstance(res, dict) and not res.get("error") and "BatteryNotFound" not in json.dumps(res)


def holding() -> bool:
    return (read_json(PW_HOLD_FILE) or {}).get("v") == 2


def cable_status(connection: str) -> str:
    """The live stream's connectionState in chargerStatus terms."""
    return "chrgr_sts_not_connected" if connection == "disconnected" else f"stream_{connection}"


def sched_key(sched: list | None) -> list:
    """The switched-on entries of a schedule list, for telling whether it was changed.
    Rivian keeps switched-off entries that weren't sent, so they don't count."""
    return sorted((tuple(sorted(e.get("weekDays") or [])), e.get("startTime"), e.get("duration"),
                   e.get("amperage")) for e in (sched or []) if e.get("enabled"))


def original_variants(sched: list) -> list[list]:
    """The saved schedules, then the same with one shared location, then the first alone.
    When every saved entry is disabled all three mean "charge any time"."""
    out = [sched]
    if len(sched) > 1:
        loc = sched[-1]["location"]
        out.append([{**e, "location": loc} for e in sched])
        out.append([sched[0]])
    return out


async def restore(cfg: dict) -> None:
    if os.path.exists(PW_HOLD_FILE):  # the last stop couldn't reach Tesla
        c = Charger(cfg, False)
        await c.hold_powerwalls(False)
        await c.rivian.close()
        print("Powerwalls: " + ("still held, try again" if os.path.exists(PW_HOLD_FILE) else "own settings restored"))
    failed = os.path.exists(PW_HOLD_FILE)
    async with Rivian(**json.load(open(os.path.join(SECRETS, "rivian.json")))) as r:
        for v in cfg["vehicles"]:
            path = backup_file(v["id"])
            if not os.path.exists(path):
                print(f"{v['name']}: no saved original schedule, left as is")
                continue
            orig = json.load(open(path))
            variants = original_variants(orig)
            amps = max((e.get("amperage") or 0 for e in orig), default=0) or cfg["max_amps"]
            loc = home_points(orig, cfg)[0]
            reset = [{"weekDays": DAYS, "startTime": 0, "duration": 1440, "location": loc,
                      "amperage": amps, "enabled": True}]  # see Charger.send_original
            resp = await (await r.set_charging_schedules(v["id"], reset)).json()
            if ((resp.get("data") or {}).get("setChargingSchedules") or {}).get("success") \
                    and orig and not any(e.get("enabled") for e in orig):
                print(f"{v['name']}: restored (charge any time at {amps} A)")
                continue
            for sched in variants:
                resp = await (await r.set_charging_schedules(v["id"], sched)).json()
                ok = ((resp.get("data") or {}).get("setChargingSchedules") or {}).get("success")
                print(f"{v['name']}: {'restored' if ok else 'rejected'} {len(sched)} schedule(s)")
                if ok:
                    break
            else:
                failed = True
    if failed:  # keep state.json, so it's clear this isn't finished
        raise SystemExit("Not everything is back yet. Try again.")
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)


async def fetch_vehicles() -> list[dict]:
    async with Rivian(**json.load(open(os.path.join(SECRETS, "rivian.json")))) as r:
        data = await (await r.get_user_information()).json()
    out = []
    for v in (((data.get("data") or {}).get("currentUser") or {}).get("vehicles") or []):
        name = v.get("name") or (v.get("vehicle") or {}).get("model") or "Rivian"
        out.append({"id": v["id"], "name": name, "enabled": True})
    return out


def set_home(place: str) -> int:
    """Look up a place with Open-Meteo's free geocoder and save it as home_location."""
    import urllib.parse
    import urllib.request
    url = ("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&format=json&name="
           + urllib.parse.quote(place))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "solar-charger"})
        with urllib.request.urlopen(req, timeout=10) as r:
            hit = (json.load(r).get("results") or [None])[0]
    except Exception as e:
        print(f"Couldn't look that up ({e}).")
        return 1
    if not hit:
        print(f"Couldn't find {place}. Try the nearest city.")
        return 1
    src = CONFIG_FILE if os.path.exists(CONFIG_FILE) else os.path.join(HERE, "config.example.json")
    cfg = json.load(open(src))
    cfg["home_location"] = {"latitude": round(hit["latitude"], 2), "longitude": round(hit["longitude"], 2)}
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, CONFIG_FILE)
    print("Home set to " + ", ".join(x for x in (hit.get("name"), hit.get("admin1"), hit.get("country")) if x) + ".")
    return 0


def add_vehicles(found: list[dict]) -> None:
    """Merge the account's vehicles into config.json (made from the example if missing).
    Cars already there keep their name and on/off setting."""
    src = CONFIG_FILE if os.path.exists(CONFIG_FILE) else os.path.join(HERE, "config.example.json")
    cfg = json.load(open(src))
    old = {v["id"]: v for v in cfg.get("vehicles", []) if not v["id"].startswith("PASTE-")}
    cfg["vehicles"] = [{**v, **{k: old[v["id"]][k] for k in ("name", "enabled") if k in old.get(v["id"], {})}}
                       for v in found]
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, CONFIG_FILE)
    added = [v["name"] for v in found if v["id"] not in old]
    print(f"Cars in config.json: {', '.join(v['name'] for v in cfg['vehicles']) or 'none found'}"
          + (f" (added {', '.join(added)})" if added else ""))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--list-vehicles", action="store_true", help="print your vehicle ids for config.json")
    ap.add_argument("--add-vehicles", action="store_true", help="add your vehicles to config.json")
    ap.add_argument("--set-home", metavar="PLACE", help="look up a city or address and save it as home")
    a = ap.parse_args()
    if a.list_vehicles:
        for v in asyncio.run(fetch_vehicles()):
            print(json.dumps(v, ensure_ascii=False))
        return
    if a.set_home:
        raise SystemExit(set_home(a.set_home))
    if a.add_vehicles:
        add_vehicles(asyncio.run(fetch_vehicles()))
        return
    if not os.path.exists(CONFIG_FILE):
        raise SystemExit("No config.json yet: copy config.example.json and fill it in (see README).")
    cfg = json.load(open(CONFIG_FILE))
    setup_logging()
    if a.restore:
        asyncio.run(restore(cfg))
        return
    asyncio.run(Charger(cfg, a.dry_run).run(a.once))


if __name__ == "__main__":
    main()
