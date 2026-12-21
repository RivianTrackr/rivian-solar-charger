# Changelog

New features get a minor version (1.2.0). Fixes and polish get a patch version (1.2.1). Versions before 1.0.0 were private builds, before the repo went public.

## 1.5.0 (2026-12-21)

### New
- **An app icon**: a sun with a charging bolt, on the popover's sky. It shows in the About window and on alerts. The layers for Apple's Icon Composer (Liquid Glass) are in `assets/icon-layers`.

## 1.4.1 (2026-12-21)

### Changed
- Updates and Troubleshooting moved from Home to a new Advanced tab in Settings.

## 1.4.0 (2026-12-21)

### New
- **Automatic updates.** New releases from GitHub install by themselves, checked every 6 hours and only while no car is charging. Settings, sign-ins and logs are kept, and you get a notification. Turn it off or check now in Settings under Advanced, or run `updater.py --check` and `--now`. A git clone is left alone.

## 1.3.2 (2026-12-21)

### Fixed
- Settings, status and sign-in files are now readable by your user only. The Tesla sign-in file was being rewritten with group read, so the service now locks these down at every check, and the installer and Settings write them that way too.
- A restart no longer re-saves a car's "original" schedule. Rivian keeps switched-off entries it wasn't sent, and that made every restart look like a change made in the Rivian app.
- The sun is now a soft glow in the sky card's corner, behind the text, and the night sky is just stars, so the card no longer sets space aside for them.

## 1.3.1 (2026-12-20)

### Fixed
- A car unplugged after a drive no longer shows as plugged in. Rivian's charger state can say "ready" for hours after the cable comes out, so the service now reads the cable status instead.
- A car that isn't plugged in is left alone: no schedules are sent to it while it's away, and the popover says "No car plugged in".
- A car switched off in Settings no longer gets its own schedule sent again on every restart.
- The sun in the sky card no longer overlaps the first car when there's no status line.

## 1.3.0 (2026-12-19)

### New
- **A new popover in place of the menu**, light and dark: a sky card (sunny by day, starry at night) with what's happening and every car, its battery, limit and finish time, plus tiles for solar, Powerwalls and home, the sun hour by hour, and today's energy in miles too.
- Clear states for waiting on the Powerwalls, turned off, a grid outage, an expired sign-in (with a Sign in again button) and a car left on Rivian's own schedule.
- The service reports each car's charging rate and whether it's plugged in, the hourly sun forecast, and the grid's state.

## 1.2.0 (2026-12-19)

### New
- **One-line installer.** `install.sh` walks through setup in plain language: downloads the app, sets up Python (fetching one with uv if needed, no admin password), signs in to Rivian and Tesla, looks up your home from a city or ZIP code, starts the menu bar app, and runs a read-only check. Running it again updates the app and keeps your settings. It replaces `setup.sh`.
- **One-line uninstall** that works even without the folder. It stops charging, gives each car its own schedule back, returns the Powerwalls to their normal settings, removes the login items and caches, and offers to delete the folder.
- **Settings redesigned in the System Settings style:** toolbar tabs (Charging, Sun & Night, Home), grouped rows with the label on the left and the control on the right, and switches. Changes save as you make them, and a setting that doesn't add up shows a red note and isn't saved until it's fixed. Plain-language labels with a line of help under each setting, amps shown in kW too, and options dimmed while the one they depend on is off.
- **Menu in the Control Center style,** like Bluetooth: a bold title with a blue switch, each car as a row with a round icon (blue while charging) and a battery glyph, a Settings… item, and shortcut glyphs (⌘, for Settings, ⌘L for the log). No Quit item, since the switch is the on/off.
- **New name: Solar Charger for Rivian.**
- **About window** (About Solar Charger for Rivian in the menu) with the version and links to [RivianTrackr.com](https://riviantrackr.com) and the source.
- **Grid outages:** charging pauses so the Powerwalls are kept for the house, and resumes when the grid is back.

### Fixed
- While a car charges from the grid, the Powerwalls now switch to Backup-only with grid charging off, then back. Raising the backup reserve wasn't enough: Tesla caps it at 80%, and a Powerwall 3 kept discharging below it.
- After a grid charge the Powerwalls go back to `powerwalls_normally` in `config.json` (Self-Powered, grid charging on) instead of a reading taken just before, which Tesla's cloud can leave stale.
- A schedule changed in the Rivian app while the service was off is saved as the car's new original on the next start.
- The launchd error log no longer keeps a second, never-rotated copy of the log.
- `signin.sh` exits with an error when a sign-in doesn't finish, and installing a login item retries briefly if the old one hasn't stopped yet.

## 1.1.0 (2026-12-18)
- **Home & Accounts in Settings:** your home location with a city lookup, and Rivian and Tesla sign-in status with Sign In buttons. They open a Terminal window on the Mac running the service, so passwords never pass through the app.
- Signing in to Rivian adds your cars to `config.json`, keeping the names and on/off settings of cars already there. `signin.sh rivian` or `signin.sh tesla` signs in to one account at a time.

## 1.0.0 (2026-12-18)
- **First public release.** `config.example.json` as the template (your `config.json` is never committed), `agents.py` to install and remove the login items, `--list-vehicles`, a README for new users, an unofficial-use disclaimer and the MIT license.
- Generic login item names and no hard-coded car or host names.

## 0.5.1 (2026-12-18)
- A car kept charging at 8 A after the service was turned off, because a car keeps the amps of the last schedule it received. The wait window now uses the highest amps, and restoring first resets each car's amps.
- Restore tries simpler versions of the saved schedules when Rivian rejects the full list.
- Shorter menu lines, so they don't get cut off.

## 0.5.0 (2026-12-18)
- **After sunset, charge to the limit.** Once no more sun is expected today, and until sunrise, every car charges to its own limit, from the grid rather than the Powerwalls.

## 0.4.0 (2026-12-18)
- **Sun forecast** from Open-Meteo (free, no key). On a sunny day, charging starts at a lower Powerwall level.
- Mac notifications when a sign-in expires, and today's solar and grid kWh in the menu.
- The Powerwall level matches the Tesla app, and amps are limited to Rivian's 8 to 48 A.

## 0.3.0 (2026-12-18)
- **Settings window** for levels, amps, cars and the overnight backup. The service picks up changes within a minute, and a car can be left on Rivian's own clean-energy charging.
- The battery bar keeps its color on hover.

## 0.2.0 (2026-12-18)
- **Menu bar app** with an on/off switch, live solar, home, grid and Powerwall power, and each car's battery. It can also run on a second Mac over SSH.
- Two cars on one Wall Charger.

## 0.1.0 (2026-12-18)
- **The service.** Every minute it reads Tesla and Rivian, then steers charging through each car's own charging schedule: `surplus ÷ 250 W` amps once the Powerwalls reach 95%, with a wait window keeping a plugged-in car from starting on its own. Original schedules are saved and put back on stop or on any problem.
- Overnight backup for a low car, `--dry-run`, `--once`, `--restore`, and `signin.sh`.
