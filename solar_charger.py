"""Charge the Rivians from excess Tesla solar by steering their charging schedules.

Every minute: read solar, home load and Powerwall level from Tesla's cloud, read
each car's charging state from Rivian, decide (logic.decide), then for each car:
  in the decision's targets -> a schedule window covering now, at the chosen amps
  otherwise                 -> a 1-minute window kept 2 hours ahead, so it waits
  on exit, on a sign-in problem, or when Tesla can't be read for a while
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
import os
import signal
import time
from datetime import datetime

import weather
from logic import Car, Reading, State, decide, in_window

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS = os.path.join(HERE, ".secrets")
PW_HOLD_FILE = os.path.join(SECRETS, "powerwall_hold.json")
STATE_FILE = os.path.join(HERE, "state.json")
STATUS_FILE = os.path.join(HERE, "status.json")
CONFIG_FILE = os.path.join(HERE, "config.json")
os.environ.setdefault("PW_AUTH_PATH", SECRETS)

import pypowerwall  # noqa: E402
from rivian import Rivian  # noqa: E402
from rivian.exceptions import (  # noqa: E402
    RivianExpiredTokenError, RivianUnauthenticated, RivianApiRateLimitError)

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
CAR_PROPS = {"chargerState", "batteryLevel", "batteryLimit"}
log = logging.getLogger("solar-charger")


def backup_file(vid: str) -> str:
    return os.path.join(SECRETS, f"original_schedule_{vid}.json")


def setup_logging() -> None:
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(
        os.path.join(HERE, "logs", "solar-charger.log"), maxBytes=2_000_000, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(fh)
    log.addHandler(sh)
    log.setLevel(logging.INFO)
    logging.getLogger("pypowerwall").setLevel(logging.WARNING)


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
        self.tesla_ok_at = time.time()
        self.fallen_back = False
        self.original: dict[str, list] = {}
        self.today = {"day": "", "solar_kwh": 0.0, "grid_kwh": 0.0}
        self.tally_at = 0.0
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
            except Exception as e:  # a bad state file should never stop the service
                log.warning("ignoring state.json: %s", e)

    def save_state(self) -> None:
        if not self.dry:
            write_private(STATE_FILE, {"state": vars(self.state), "written": self.written,
                                        "today": self.today})

    def write_status(self, **kw) -> None:
        """Latest check, for the menu bar app. Written in dry runs too."""
        kw.update(checked_at=datetime.now().isoformat(timespec="seconds"), dry_run=self.dry,
                  fallen_back=self.fallen_back)
        try:
            tmp = STATUS_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(kw, f, indent=1)
            os.replace(tmp, STATUS_FILE)
        except OSError as e:
            log.warning("could not write status: %s", e)

    # ---------- Rivian ----------
    async def ensure_backups(self) -> None:
        for v in self.vehicles:
            path = backup_file(v["id"])
            if os.path.exists(path):
                self.original[v["id"]] = json.load(open(path))
                continue
            data = await (await self.rivian.get_charging_schedules(v["id"])).json()
            orig = data["data"]["getVehicle"]["chargingSchedules"]
            self.original[v["id"]] = orig
            if not self.dry:
                write_private(path, orig)
            log.info("backed up %s's original schedule: %s", v["name"], json.dumps(orig))

    def home(self, vid: str) -> dict:
        # An original schedule can be empty once smart charging is off, so config is the default.
        orig = self.original.get(vid) or []
        if orig and orig[0].get("location"):
            return orig[0]["location"]
        return self.cfg["home_location"]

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
        reset = await self.send(v, self.window(v["id"], 0, 1440, amps), f"{why}, reset to {amps} A")
        if reset and orig and not any(e.get("enabled") for e in orig):
            return True
        for i, sched in enumerate(original_variants(orig)):
            if await self.send(v, sched, why if i == 0 else f"{why}, simpler version {i}"):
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
            self.cars[v["id"]] = {"state": val("chargerState") or "", "battery": val("batteryLevel"),
                                  "limit": val("batteryLimit")}
        self.cars_read_at = time.time()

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
            car = Car(v["name"], "active" in c["state"], float(c["battery"]), float(c["limit"] or 100))
            cars.append(car)
            status_cars.append({"name": car.name, "battery": round(car.battery, 1), "limit": car.limit,
                                "charging": car.charging, "state": c["state"]})
        if not cars:
            return

        self.tally(cars, now)
        await self.refresh_sun()
        r = Reading(solar_w=p["solar"], load_w=p["load"], pw_level=pw_level, cars=cars, sun=self.sun)
        d = decide(r, self.state, self.cfg, now)
        car_txt = ", ".join(f"{c.name} {c.battery:.0f}%{' charging' if c.charging else ''}" for c in cars)
        log.info("solar %5.0f W | home %5.0f W | grid %+6.0f W | PW %5.1f%% | %s | %s",
                 p["solar"], p["load"], p["site"], pw_level, car_txt, d.reason)
        if await self.apply(d.mode, d.amps, d.targets, now):
            self.state = d.state
        hold = (d.mode == "backup" and any(c.charging for c in cars)
                and (self.cfg.get("weather") or {}).get("grid_not_powerwalls", True))
        try:
            await self.hold_powerwalls(hold, pw_level)
        except Exception as e:
            log.warning("Powerwall reserve change failed: %s", e)
        self.fallen_back = False
        self.save_state()
        self.write_status(
            mode=d.mode, amps=d.amps, reason=d.reason, targets=d.targets, solar_w=round(p["solar"]),
            home_w=round(p["load"]), grid_w=round(p["site"]), powerwall=round(pw_level, 1),
            surplus_w=round(d.surplus_w), cars=status_cars, sun=self.sun, today=self.today)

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
    async def hold_powerwalls(self, want: bool, pw_level: float | None = None) -> None:
        """While a car charges from the grid, keep the Powerwalls out of it: switch them to
        Backup-only mode (they don't discharge while the grid is up) with grid charging off
        (so they don't refill from the grid), and put both back afterwards.
        A raised backup reserve isn't enough: a Powerwall 3 was seen discharging below it.
        Holds saved by older versions may also carry a reserve to put back."""
        held = None
        if os.path.exists(PW_HOLD_FILE):
            try:
                held = json.load(open(PW_HOLD_FILE))
            except ValueError:
                held = None
        if want and pw_level is not None and (not held or "mode" not in held):
            if self.dry:
                log.info("DRY RUN, would hold the Powerwalls in Backup-only mode")
                return
            held = dict(held or {})
            mode = await asyncio.to_thread(self.pw.get_mode, True)
            if mode and mode != "backup":
                res = await asyncio.to_thread(self.pw.set_mode, "backup")
                log.info("holding the Powerwalls: mode %s -> backup (%s)", mode, json.dumps(res)[:200])
                if res is None:
                    return
            held["mode"] = mode or "self_consumption"
            write_private(PW_HOLD_FILE, held)
            # Backup-only mode refills the Powerwalls from the grid; keep that for the sun.
            gc = await asyncio.to_thread(self.pw.get_grid_charging)
            if gc:
                res = await asyncio.to_thread(self.pw.set_grid_charging, False)
                log.info("holding the Powerwalls: grid charging off (%s)", json.dumps(res)[:200])
                if res is not None:
                    held["grid_charging"] = True
                    write_private(PW_HOLD_FILE, held)
        elif not want and held:
            if self.dry:
                return
            ok = True
            if held.get("mode") and held["mode"] != "backup":
                res = await asyncio.to_thread(self.pw.set_mode, held["mode"])
                log.info("released the Powerwalls: mode back to %s (%s)", held["mode"], json.dumps(res)[:200])
                ok = res is not None
            if held.get("grid_charging"):
                res = await asyncio.to_thread(self.pw.set_grid_charging, True)
                log.info("released the Powerwalls: grid charging back on (%s)", json.dumps(res)[:200])
                ok = ok and res is not None
            if "original" in held:
                res = await asyncio.to_thread(self.pw.set_reserve, held["original"])
                log.info("released the Powerwalls: reserve back to %s%% (%s)", held["original"],
                         json.dumps(res)[:200])
                ok = ok and res is not None
            if ok:
                os.remove(PW_HOLD_FILE)

    async def fall_back(self, why: str) -> None:
        try:
            await self.hold_powerwalls(False)
        except Exception as e:
            log.warning("could not put the Powerwall reserve back: %s", e)
        if self.fallen_back or not self.original:
            return
        log.warning("falling back to the original schedules: %s", why)
        ok = True
        for v in self.vehicles:
            if v["id"] in self.original:
                ok &= await self.send_original(v, f"fallback: {why}")
        if ok:
            self.fallen_back = True
            self.written = {}
            self.state = State()
            self.save_state()

    async def run(self, once: bool) -> None:
        await self.ensure_backups()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        names = " and ".join(v["name"] for v in self.active) or "no cars"
        log.info("started%s for %s", " (dry run)" if self.dry else "", names)
        try:
            while not stop.is_set():
                try:
                    await self.check()
                except (RivianUnauthenticated, RivianExpiredTokenError) as e:
                    log.error("Rivian sign-in expired (%s). Run signin.sh again.", e)
                    msg = "Rivian sign-in expired. Run signin.sh in the solar-charger folder."
                    self.write_status(mode="idle", amps=0, error=msg, alert=msg)
                    await self.fall_back("Rivian sign-in expired")
                    return
                except RivianApiRateLimitError:
                    log.warning("Rivian rate limit, waiting 5 minutes")
                    await asyncio.sleep(300)
                except Exception as e:
                    log.exception("check failed: %s", e)
                if once:
                    break
                try:
                    await asyncio.wait_for(stop.wait(), self.cfg["check_every_s"])
                except asyncio.TimeoutError:
                    pass
        finally:
            if not once:
                await self.fall_back("service stopped")
            await self.rivian.close()
            log.info("stopped")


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
    async with Rivian(**json.load(open(os.path.join(SECRETS, "rivian.json")))) as r:
        for v in cfg["vehicles"]:
            path = backup_file(v["id"])
            if not os.path.exists(path):
                print(f"{v['name']}: no saved original schedule, left as is")
                continue
            orig = json.load(open(path))
            variants = original_variants(orig)
            amps = max((e.get("amperage") or 0 for e in orig), default=0) or cfg["max_amps"]
            loc = orig[-1]["location"] if orig else cfg["home_location"]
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
    a = ap.parse_args()
    if a.list_vehicles:
        for v in asyncio.run(fetch_vehicles()):
            print(json.dumps(v, ensure_ascii=False))
        return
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
