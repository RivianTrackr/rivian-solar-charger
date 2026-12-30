<img src="assets/icon.png" width="128" alt="Solar Charger for Rivian icon">

# Solar Charger for Rivian

Charge your Rivian from extra solar, with Tesla Powerwall. By [RivianTrackr](https://riviantrackr.com).

It sends your Rivian the solar your Powerwalls would otherwise export, then fills the car from the grid after sunset if the sun fell short, so it's full by morning anyway. A free, open source Mac app with a menu bar icon.

<p>
  <img src="docs/popover-light.png" width="300" alt="The popover on a sunny afternoon: one car charging from the sun, the other next up">
  <img src="docs/popover-dark.png" width="300" alt="The popover at night: topping up a car from the grid">
</p>

A small service for a Mac at home. Every minute it reads your solar, home use and Powerwall level from Tesla, and your cars' battery from Rivian. It then steers charging through the cars' own **charging schedules**, so it needs no phone key or Bluetooth, and nothing is installed in the car or the charger.

It comes with a native macOS menu bar app to watch it, switch it on or off, and change settings. A second Mac can run the same menu over SSH.

> **Unofficial.** Not affiliated with Rivian or Tesla. It uses Rivian's and Tesla's private app APIs through community libraries, and an app update on their side can break it. When anything goes wrong it puts each car's own schedule back. Use at your own risk.

## What it does

- **Extra solar:** once the Powerwalls reach a level you pick (95% by default) and there's enough surplus for at least 8 A, a plugged-in car charges at `surplus ÷ 250 W` amps, up to 48 A. Amps drop right away when a cloud passes and rise at most every 2 minutes. Charging stops after 5 low checks, or when the Powerwalls drop below 85%.
- **Sun forecast** (Open-Meteo, free, no key): on a sunny day, with 4 or more hours of sun still to come, it starts at a lower Powerwall level (70%), because the sun will fill them anyway. Once no more sun is expected today and the panels make less than 2 kW, and until sunrise, every car charges to its own limit, so you wake up with a full car. On a bright but cloudy day it goes by what the panels really make, not just the forecast.
- **After sunset, your choice:** charging to the limit is the default. Pick **Only if they're low** and a car below 40% gets topped up to 45% between midnight and 6 AM, and otherwise waits for the sun. You can change those numbers. Pick **Not at all** and your cars only charge from extra solar.
- **Grid, not Powerwalls:** while a car charges from the grid, it switches the Powerwalls to Backup-only mode with grid charging off, so they neither empty into the car nor refill from the grid. Afterwards your own mode and grid charging setting come back. (A raised backup reserve wasn't enough: a Powerwall 3 kept discharging below it.)
- **Cheaper night rates:** if your power costs more in the evening, turn on **Wait for a cheaper rate** in Settings and pick a time. Grid charging holds off until then.
- **Home only:** a car that's away, at a fast charger or a friend's house, is left alone and isn't counted. It compares the car's GPS with your Tesla system's address.
- **Outages:** when Tesla reports the grid down, charging pauses so the Powerwalls are kept for the house, and resumes when the grid is back.
- **Both cars, one charger:** every car below its limit gets the same schedule window, and only the one that's plugged in draws power. If two ever draw at once, only the emptier one keeps its window.
- **Waiting:** while it waits for the sun, it keeps a 1-minute schedule window 2 hours ahead, so a plugged-in car doesn't start on its own.
- **Your own schedules:** if you change a car's charging schedule in the Rivian app while the service is off, it saves the new one the next time it starts.
- **Safety:** on stop, before the Mac sleeps, on a sign-in problem, or after 15 minutes without Tesla data, it gives each car back the schedule it had (saved on the first run in `.secrets/`).
- **Notifications** when a Rivian or Tesla sign-in expires, and a daily "from the sun today" total in the menu.

## What you need

- A Mac that stays on at home, with Python 3.11 or newer. A Mac mini works well. So does a laptop that's plugged in with the lid open, see [On a laptop](#on-a-laptop). Built and tested on macOS 27.
- Tesla solar with Powerwalls, on a Tesla account
- A Rivian, and a home charger that the car's charging schedule controls. It was built with the Rivian Wall Charger and tested with an R1S and an R2.
- Turn off **clean energy / smart charging for home** in the Rivian app for the cars you charge this way, so the two don't fight.

## Install

On the Mac that stays home, open **Terminal** (in Applications, Utilities) and paste this line:

```bash
/bin/zsh -c "$(curl -fsSL https://raw.githubusercontent.com/RivianTrackr/rivian-solar-charger/main/install.sh)"
```

The installer walks you through six steps in plain language, in about 5 minutes:

1. Downloads the app to a `solar-charger` folder in your home folder.
2. Sets up Python. If your Mac doesn't have a recent one, it offers to fetch one with [uv](https://docs.astral.sh/uv/), kept inside your home folder. No admin password needed.
3. Signs you in to Rivian (your password stays hidden, and Rivian texts you a code). It adds your cars.
4. Signs you in to Tesla through your web browser.
5. Asks for your city or ZIP code, for the sun forecast.
6. Starts the menu bar app, and runs one read-only check to show it can see your solar and cars.

Passwords are never saved. Only the session tokens Rivian and Tesla hand back are kept, in `solar-charger/.secrets/`.

When it's done, turn off smart charging for home in the Rivian app, then click the sun icon in the menu bar and switch it on.

- **Updates:** new releases from this repo install by themselves, checked every 6 hours and only while no car is charging. Your settings and sign-ins are kept. Turn it off, or check now, in Settings under Advanced. With it off, a notification and the menu tell you about a new version instead.

Prefer git? Clone the repo anywhere and run `./install.sh` inside it. A git clone updates with `git pull` instead.

## On a laptop

It can only steer charging while the Mac is awake and at home on your internet.

- While it's on and the Mac is plugged in, it keeps the Mac awake. The screen can still turn off. You can turn this off in Settings under Advanced.
- Closing the lid or unplugging lets the Mac sleep. Right before it does, your cars get their own schedules back and the Powerwalls their own settings. It picks up again when the Mac wakes.
- With their own schedule back, a plugged-in car may charge right away, and self-powered Powerwalls will help feed it.

## Uninstall

Paste this into Terminal:

```bash
/bin/zsh -c "$(curl -fsSL https://raw.githubusercontent.com/RivianTrackr/rivian-solar-charger/main/install.sh)" - --uninstall
```

Or, if you still have the folder: `~/solar-charger/install.sh --uninstall`.

It stops charging and gives each car its own Rivian charging schedule back, puts the Powerwalls back to their normal settings, removes the menu bar icon and login items, and then asks whether to delete the folder with your settings and sign-ins. Afterwards you can turn smart charging back on in the Rivian app.

## Menu bar

The icon is a dimmed sun while off, a sun while it waits, a car with a bolt while charging, and a warning triangle on a problem. Click it for a popover that follows your Mac's light or dark mode:

- A sky card, blue by day and starry at night, with what's happening (from the sun, from the grid, waiting for the Powerwalls, an outage or an expired sign-in) and each car's battery, its limit and when it should be done.
- Solar, Powerwalls and home power, the sun hour by hour for the rest of today or tomorrow, and today's energy from the sun and the grid in miles too (2.5 mi per kWh, or `miles_per_kwh` in `config.json`).
- A switch to turn it all on or off.

**Settings** opens a System Settings style window with four tabs. **Charging** has the Powerwall levels, amps and which cars charge from solar. **Sun & Night** has the forecast options, overnight charging and the start time for a cheaper rate. **Home** has your location and the Rivian and Tesla sign-ins. **Advanced** has updates, keeping the Mac awake, the activity log and Restore original schedules. Changes save as you make them, and the service picks them up at its next check.

<p>
  <img src="docs/settings-charging.png" width="260" alt="Settings, Charging tab">
  <img src="docs/settings-sun.png" width="260" alt="Settings, Sun and Night tab">
  <img src="docs/settings-home.png" width="260" alt="Settings, Home tab">
</p>

To watch from a second Mac, clone the repo to the same path there, make sure `ssh yourhost` works with a key, and run:

```bash
python3 -m venv .venv && .venv/bin/pip install pyobjc-framework-Cocoa pyobjc-framework-WebKit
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
.venv/bin/python updater.py --check                  # installed and latest version
.venv/bin/python updater.py --now                    # install the latest release now
./signin.sh [rivian|tesla]                           # when a sign-in expires
tail -f logs/solar-charger.log
```

Tests: `.venv/bin/python -m unittest discover -s tests`

## Good to know

- Changes take 20 to 60 seconds to reach the car.
- The amps a car charges at stick from the last schedule it received. When the service stops, it first sends an all-day window at your saved amps to reset them.
- The activity log leaves out your home's location, serial numbers and email, so it's safe to paste into a bug report. Your cars' names are in it.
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
