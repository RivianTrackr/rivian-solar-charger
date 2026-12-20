# Rivian solar charger

Charge your Rivian from extra Tesla solar, and have it full by morning anyway.

A small service for a Mac at home. Every minute it reads your solar, home use and Powerwall level from Tesla, and your cars' battery from Rivian. It then steers charging through the cars' own **charging schedules**, so it needs no phone key or Bluetooth, and nothing is installed in the car or the charger.

It comes with a native macOS menu bar app to watch it, switch it on or off, and change settings. A second Mac can run the same menu over SSH.

> **Unofficial.** Not affiliated with Rivian or Tesla. It uses Rivian's and Tesla's private app APIs through community libraries, and an app update on their side can break it. When anything goes wrong it puts each car's own schedule back. Use at your own risk.

## What it does

- **Extra solar:** once the Powerwalls reach a level you pick (95% by default) and there's enough surplus for at least 8 A, a plugged-in car charges at `surplus ÷ 250 W` amps, up to 48 A. Amps drop right away when a cloud passes and rise at most every 2 minutes. Charging stops after 5 low checks, or when the Powerwalls drop below 85%.
- **Sun forecast** (Open-Meteo, free, no key): on a sunny day, with 4 or more hours of sun still to come, it starts at a lower Powerwall level (70%), because the sun will fill them anyway. Once no more sun is expected today, and until sunrise, every car charges to its own limit, so you wake up with a full car.
- **Grid, not Powerwalls:** while a car charges from the grid, it switches the Powerwalls to Backup-only mode with grid charging off, so they neither empty into the car nor refill from the grid. Afterwards it sets them back to `powerwalls_normally` in `config.json` (Self-Powered, grid charging on). (A raised backup reserve wasn't enough: a Powerwall 3 kept discharging below it.)
- **Outages:** when Tesla reports the grid down, charging pauses so the Powerwalls are kept for the house, and resumes when the grid is back.
- **Both cars, one charger:** every car below its limit gets the same schedule window, and only the one that's plugged in draws power. If two ever draw at once, only the emptier one keeps its window.
- **Waiting:** while it waits for the sun, it keeps a 1-minute schedule window 2 hours ahead, so a plugged-in car doesn't start on its own.
- **Your own schedules:** if you change a car's charging schedule in the Rivian app while the service is off, it saves the new one the next time it starts.
- **Safety:** on stop, a sign-in problem, or 15 minutes without Tesla data, it gives each car back the schedule it had (saved on the first run in `.secrets/`).
- **Notifications** when a Rivian or Tesla sign-in expires, and a daily "from the sun today" total in the menu.

## What you need

- A Mac that stays on at home (a Mac mini works well), with Python 3.11 or newer
- Tesla solar with Powerwalls, on a Tesla account
- A Rivian, and a home charger that the car's charging schedule controls. It was built with the Rivian Wall Charger and tested with an R1S and an R2.
- Turn off **clean energy / smart charging for home** in the Rivian app for the cars you charge this way, so the two don't fight.

## Setup

```bash
git clone https://github.com/RivianTrackr/rivian-solar-charger.git
cd rivian-solar-charger
./setup.sh
```

`setup.sh` creates a Python environment, signs you in to Rivian and Tesla (passwords stay in the Terminal window and are never saved, only session tokens go in `.secrets/`), adds your cars to `config.json`, and starts the menu bar app.

Then open the menu, choose **Settings…**, and on the **Home** tab set your home location (type a city and press Find, or enter latitude and longitude). It's used for the sun forecast. That tab also shows whether Rivian and Tesla are signed in, with buttons to sign in again when a session expires.

Try a read-only check, then turn it on from the menu bar switch:

```bash
.venv/bin/python solar_charger.py --dry-run --once
```

## Menu bar

The icon is a dimmed sun while off, a sun while it waits, a car with a bolt while charging, and a warning triangle on a problem. The menu shows solar, home, grid and Powerwall power, each car's battery, the sun forecast and today's solar energy. **Settings…** (⌘,) opens a System Settings style window with three tabs. **Charging** has the Powerwall levels, amps and which cars charge from solar. **Sun & Night** has the forecast options and overnight charging. **Home** has your location and the Rivian and Tesla sign-ins. Changes save as you make them, and the service picks them up at its next check.

To watch from a second Mac, clone the repo to the same path there, make sure `ssh yourhost` works with a key, and run:

```bash
python3 -m venv .venv && .venv/bin/pip install pyobjc-framework-Cocoa
.venv/bin/python agents.py install menubar --remote yourhost
```

## Commands

```bash
.venv/bin/python solar_charger.py --dry-run --once   # one read-only check
.venv/bin/python solar_charger.py --dry-run          # watch decisions, change nothing
.venv/bin/python solar_charger.py --restore          # put every original schedule back
.venv/bin/python solar_charger.py --add-vehicles     # add your cars to config.json
.venv/bin/python agents.py install service           # same as the menu's switch
.venv/bin/python agents.py uninstall service
./signin.sh [rivian|tesla]                           # when a sign-in expires
tail -f logs/solar-charger.log
```

Tests: `.venv/bin/python -m unittest discover -s tests`

## Good to know

- Changes take 20 to 60 seconds to reach the car.
- The amps a car charges at stick from the last schedule it received. When the service stops, it first sends an all-day window at your saved amps to reset them.
- Rivian accepts 8 to 48 A on a schedule.
- `watts_per_amp` (250) assumes 240 V. Change it in `config.json` if yours differs.
- The Powerwall level is read on the Tesla app's scale, which hides a 5% reserve.

## Built on

- [rivian-python-client](https://github.com/bretterer/rivian-python-client) for Rivian's API
- [pypowerwall](https://github.com/jasonacox/pypowerwall) for Tesla's API, in cloud mode
- [Open-Meteo](https://open-meteo.com) for the sun forecast
- [PyObjC](https://pyobjc.readthedocs.io) for the menu bar app

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT
