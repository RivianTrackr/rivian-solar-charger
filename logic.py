"""Decision logic for solar-surplus charging. Pure functions, no network.

There is one Wall Charger, so the cars are steered together: every car that
still needs charge and is plugged in gets the same schedule window. A car that
isn't plugged in is left alone, so nothing is sent to it while it's away.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime


@dataclass
class Car:
    name: str
    charging: bool          # Rivian says this car is drawing power
    battery: float          # percent
    limit: float            # percent
    plugged: bool = True    # the charge port reports a cable

    @property
    def needs_charge(self) -> bool:
        return self.battery < self.limit - 0.5


@dataclass
class Reading:
    solar_w: float          # Tesla solar production
    load_w: float           # Tesla home load, which includes a charging car
    pw_level: float         # Powerwall charge, percent
    cars: list[Car]
    sun: dict | None = None # weather.summarize(): sun_left_today_h, sun_today_h, sun_tomorrow_h


@dataclass
class State:
    mode: str = "idle"      # idle | solar | backup
    amps: int = 0
    above_count: int = 0    # checks in a row with enough surplus to start
    below_count: int = 0    # checks in a row with too little surplus to continue
    last_change: float = 0.0  # epoch seconds of the last amps change
    bright_at: float = 0.0     # last time the panels made enough to charge a car
    bright_since: float = 0.0  # start of the current bright spell, 0 when there is none


@dataclass
class Decision:
    mode: str
    amps: int
    reason: str
    targets: list[str] = field(default_factory=list)  # cars that get a charge window
    surplus_w: float = 0.0
    state: State = field(default_factory=State)


STEADY_S = 600  # how long the panels must be dim, or bright again, before it counts


def in_window(now: datetime, start: str, end: str) -> bool:
    s = dtime.fromisoformat(start)
    e = dtime.fromisoformat(end)
    t = now.time()
    return s <= t < e if s <= e else (t >= s or t < e)


def top_up_target(b: dict) -> int:
    """Where the overnight top-up stops. Settings saved before 1.2.2 only have the points above the floor."""
    return max(b["floor_percent"], b.get("target_percent", b["floor_percent"] + b.get("overshoot_percent", 5)))


def decide(r: Reading, st: State, cfg: dict, now: datetime) -> Decision:
    wpa = cfg["watts_per_amp"]
    min_a, max_a = cfg["min_amps"], cfg["max_amps"]
    ts = now.timestamp()
    new = State(**vars(st))

    charging = [c for c in r.cars if c.charging]
    car_w = st.amps * wpa * len(charging) if st.mode != "idle" else 0
    house_w = max(0.0, r.load_w - car_w)
    surplus = r.solar_w - house_w - cfg["margin_w"]
    target = max(0, min(max_a, int(surplus // wpa)))

    # What the panels really make. The forecast only counts direct sunshine, so a bright but
    # cloudy day looks like no sun at all.
    if r.solar_w >= min_a * wpa:
        new.bright_at = ts
        new.bright_since = st.bright_since or ts
    else:
        new.bright_since = 0.0
    if st.mode == "backup":  # passing clouds shouldn't switch grid charging on and off
        bright = new.bright_since > 0 and ts - new.bright_since >= STEADY_S
    else:
        bright = ts - new.bright_at < STEADY_S

    # Weather: with plenty of sun still to come, the Powerwalls will fill anyway,
    # so the car can start sooner.
    w = cfg.get("weather") or {}
    use_sun = bool(w.get("enabled") and r.sun)
    start_lvl, stop_lvl = cfg["pw_start_percent"], cfg["pw_stop_percent"]
    sunny_now = use_sun and r.sun["sun_left_today_h"] >= w["sunny_hours"]
    if sunny_now:
        start_lvl = min(start_lvl, w["sunny_start_percent"])
        stop_lvl = min(stop_lvl, w["sunny_start_percent"] - 10)

    needy = [c for c in r.cars if c.needs_charge]
    # Two cars charging at once (a second outlet): only the emptier one keeps going.
    if len([c for c in needy if c.charging]) > 1:
        needy = [min((c for c in needy if c.charging), key=lambda c: c.battery)]

    def done(mode, amps, reason, cars=(), reset=False):
        if reset:
            new.above_count = new.below_count = 0
        if amps != st.amps or mode != st.mode:
            new.last_change = ts
        new.mode, new.amps = mode, amps
        return Decision(mode, amps, reason, [c.name for c in cars], surplus, new)

    def level(c):
        return f"{c.name} {c.battery:.0f}%"

    # 1. Every car at its limit, or the ones that aren't aren't plugged in: nothing to do.
    if not needy:
        return done("idle", 0, "cars at their limits", reset=True)
    needy = [c for c in needy if c.plugged]
    if not needy:
        return done("idle", 0, "no car plugged in", reset=True)

    # 2. No more sun today (before sunrise, or none left in the forecast and the panels are dim):
    #    charge every car to its own limit from the grid or Powerwalls, so it's ready by morning.
    #    With grid_wait on, not before grid_start, for plans that cost more in the evening.
    wait_until = None
    to_limit = use_sun and w.get("charge_when_no_sun", True)
    if to_limit:
        hhmm = now.strftime("%H:%M")
        rise = r.sun.get("sunrise")
        dark = bool(rise) and hhmm < rise
        start = w.get("grid_start", "23:00") if w.get("grid_wait") else None
        after = bool(r.sun.get("sunset")) and hhmm >= r.sun["sunset"]
        done_today = dark or (r.sun["sun_left_today_h"] < 0.5 and (after or not bright))
        if done_today and start and not in_window(now, start, rise or "07:00"):
            wait_until = start
        elif done_today:
            b = cfg["backup"]
            return done("backup", b["amps"],
                        f"no more sun today, charging {', '.join(map(level, needy))} to the limit",
                        needy, reset=True)

    # 2b. When that's off, or there's no forecast: the overnight backup tops up a car that's low.
    b = cfg["backup"]
    if not to_limit and b["enabled"] and in_window(now, b["start"], b["end"]):
        floor = b["floor_percent"]
        top_to = top_up_target(b)
        low = [c for c in needy if c.battery < floor or (st.mode == "backup" and c.battery < top_to)]
        if low:
            return done("backup", b["amps"],
                        f"backup: {', '.join(map(level, low))}, floor {floor}%", low, reset=True)

    # 3. Solar surplus, only once the Powerwalls are nearly full.
    pw_ok = r.pw_level >= start_lvl or (st.mode == "solar" and r.pw_level >= stop_lvl)

    if st.mode == "solar":
        if not pw_ok:
            return done("idle", 0, f"Powerwalls fell to {r.pw_level:.0f}%", reset=True)
        if target < min_a:
            new.below_count += 1
            if new.below_count >= cfg["stop_after_checks"]:
                return done("idle", 0, f"surplus {surplus:.0f} W too low for {cfg['stop_after_checks']} checks",
                            reset=True)
            return done("solar", min_a, f"surplus {surplus:.0f} W low, holding {min_a} A ({new.below_count})",
                        needy)
        new.below_count = 0
        amps = st.amps
        if target < st.amps:
            amps = target  # drop right away to spare the Powerwalls
        elif target - st.amps >= cfg["amp_step"] and ts - st.last_change >= cfg["min_raise_interval_s"]:
            amps = target
        return done("solar", amps, f"surplus {surplus:.0f} W → {amps} A", needy)

    if pw_ok and target >= min_a:
        new.above_count += 1
        if new.above_count >= cfg["start_after_checks"]:
            new.above_count = 0
            return done("solar", target, f"start: surplus {surplus:.0f} W, Powerwalls {r.pw_level:.0f}%"
                        + (", sunny" if sunny_now else ""), needy)
        return done("idle", 0, f"surplus {surplus:.0f} W, waiting ({new.above_count}/{cfg['start_after_checks']})")

    new.above_count = 0
    if wait_until:
        return done("idle", 0, f"waiting for {wait_until} to charge from the grid")
    why = f"Powerwalls {r.pw_level:.0f}% of {start_lvl}%" if not pw_ok else f"surplus {surplus:.0f} W"
    return done("idle", 0, f"idle: {why}")
