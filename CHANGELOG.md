# Changelog

Everything that's changed, newest first. Versions before 1.0.0 were private builds, before the repo went public.

## 1.7.0 (2026-12-19)

### Added
- Uninstall section in the README, with a one-line uninstall that works even without the folder.
- Uninstall stops charging (cars get their own schedules back, Powerwalls their normal settings), removes every login item and cache, and offers to delete the folder with settings and sign-ins.

## 1.6.0 (2026-12-19)

### Changed
- The menu matches the Control Center menus like Bluetooth: a bold title with an accent-colored switch, each car as a row with a round icon (blue while charging), its battery level and a battery glyph, and a "Solar Charging Settings…" item. Shortcuts: ⌘, for Settings and ⌘L for the log.
- No Quit item, like Bluetooth and Wi-Fi. The switch is the on/off, and quitting only hid the icon until the next login.

## 1.5.0 (2026-12-19)

### Added
- One-line installer (`install.sh`) that walks through setup in plain language: downloads the app, sets up Python (fetching one with uv if needed, no admin password), signs in to Rivian and Tesla, looks up your home from a city or ZIP code, starts the menu bar app, and runs a read-only check. Running it again updates the app and keeps your settings. `install.sh --uninstall` removes it and gives each car its own schedule back.
- `--set-home PLACE` looks up a city or ZIP code and saves it as home.

### Changed
- `setup.sh` is replaced by `install.sh`.
- `signin.sh` exits with an error when a sign-in doesn't finish.
- Installing a login item retries for a few seconds if the old one hasn't stopped yet.

## 1.4.0 (2026-12-19)

### Changed
- Settings looks like System Settings: toolbar tabs (Charging, Sun & Night, Home), grouped rounded sections with labels on the left and controls on the right, and switches instead of checkboxes.
- Changes save as you make them. There's no Save button. A setting that doesn't make sense, like a stop level above the start level, shows a note in red and isn't saved until it's fixed.
- Options that depend on another one are dimmed while that one is off.
- Plain-language labels with a line of help under each setting, and amps shown in kW too. Sun & Night is split into Sun forecast, After sunset and Overnight top-up, and the after-sunset charging speed now sits with the options that use it.

## 1.3.0 (2026-12-19)

### Added
- Grid outages: when Tesla reports the grid down, car charging pauses so the Powerwalls are kept for the house, and resumes once the grid is back.
- A schedule changed in the Rivian app while the service was off is saved as the car's new original the next time the service starts.
- `powerwalls_normally` in `config.json`: the Powerwall mode and grid-charging setting to go back to after a grid charge (Self-Powered, grid charging on by default).

### Fixed
- After a grid charge the Powerwalls go back to `powerwalls_normally` instead of a reading taken right before the hold. Tesla's cloud is slow to show its own changes, and a stale reading could have left them in Backup-only.
- The launchd error log no longer keeps a second, never-rotated copy of the log.

## 1.2.0 (2026-12-19)

### Changed
- While a car charges from the grid, the Powerwalls now switch to Backup-only mode with grid charging off, and go back to Self-Powered with grid charging on once the car is done. Before, the service raised the backup reserve to the current level, but Tesla caps the reserve at 80% and a Powerwall 3 kept discharging below it anyway. Backup-only alone refilled the Powerwalls from the grid, so grid charging is switched off for the same window.
- The Settings note describes the new hold.

## 1.1.0 (2026-12-18)

### Added
- Settings has two tabs, **Charging** and **Home & Accounts**.
- Home location in Settings, with a city lookup (Open-Meteo geocoding), for the sun forecast.
- Rivian and Tesla sign-in status in Settings, with **Sign In…** buttons that open a Terminal window on the Mac running the service, over SSH when the menu is remote. Passwords never pass through the app.
- `signin.sh rivian` or `signin.sh tesla` signs in to one account at a time.
- Signing in to Rivian adds your cars to `config.json`, keeping the names and on/off settings of cars already there (`--add-vehicles`).

### Changed
- Saving Settings keeps any cars a sign-in added while the window was open.

## 1.0.0 (2026-12-18)

First public release.

### Added
- `config.example.json` as the template. `config.json` holds your own settings and is never committed.
- `setup.sh` for one-step setup: Python environment, sign-ins, config, and the menu bar app.
- `agents.py` installs and removes the background service and the menu bar app (`install|uninstall service|menubar [--remote HOST]`).
- `--list-vehicles` prints the vehicle ids on your Rivian account.
- README for new users, an unofficial-use disclaimer, and the MIT license.

### Changed
- Generic launch agent names (`local.solar-charger`, `local.solar-charger-menubar`, `local.solar-charger-menubar-remote`).
- Messages and the menu name cars and hosts from your config instead of hard-coded names.

## 0.6.0 (2026-12-18)

### Fixed
- A car kept charging at 8 A after the service was turned off. A car keeps the amperage of the last enabled schedule it received, and the wait window was sent at the lowest amps. The wait window now uses the highest amps.
- Restoring a car's schedules first sends an all-day window at its saved amps, so the amps reset for every car. If all its saved schedules were switched off, restore stops there.
- Restore tries simpler versions of the saved schedules when Rivian rejects the full list.

### Changed
- Shorter menu lines for the forecast and grid charging, so they don't get cut off.

## 0.5.0 (2026-12-18)

### Added
- Once no more sun is expected today, and until sunrise, every car charges to its own limit, so it's charged by morning.
- Grid charging holds the Powerwalls so they stay out of it (replaced in 1.2.0).
- Settings options: "Charge to the limit once the sun is done" and "Use the grid for it, not the Powerwalls".

### Changed
- The overnight backup floor applies only when the sun forecast is off.

## 0.4.0 (2026-12-18)

### Added
- Sun forecast from Open-Meteo (free, no key). On a sunny day, with 4 or more hours of sun still to come, charging starts at a lower Powerwall level (70% by default).
- Forecast line in the menu: hours of sun left today, or expected tomorrow.
- Mac notifications when a Rivian or Tesla sign-in expires, or Tesla data is missing for over 15 minutes.
- Daily "From the sun today" and "Backup from the grid today" totals in the menu.

### Changed
- The Powerwall level is shown on the Tesla app's scale, which hides a 5% reserve.
- Amps in Settings are limited to Rivian's 8 to 48 A.

## 0.3.0 (2026-12-18)

### Added
- Settings window: start and stop levels, house allowance, amps, which cars to charge, and the overnight backup.
- The service reloads its config every check, so Settings changes apply within a minute.
- A car can be left out, for example to keep it on Rivian's own clean-energy charging.

### Fixed
- The battery bar no longer turns blue on hover. It's now hand-drawn.

## 0.2.0 (2026-12-18)

### Added
- Native macOS menu bar app with SF Symbols: on/off switch, solar, home, grid and Powerwall power, each car's battery, and what the service is doing.
- Remote mode: the same menu on a second Mac over SSH.
- Two cars on one Wall Charger. Every car below its limit gets the same schedule window, and if two draw at once only the emptier one keeps it.

## 0.1.0 (2026-12-18)

### Added
- The service: every minute it reads solar, home use and Powerwall level from Tesla, and each car's battery from Rivian, then steers charging through the car's own charging schedules. No phone key, Bluetooth, or hardware needed.
- Charges at `surplus ÷ 250 W` amps once the Powerwalls reach 95%. Amps drop right away and rise at most every 2 minutes. Charging stops after 5 low checks or below 85%.
- A 1-minute wait window 2 hours ahead keeps a plugged-in car from starting on its own.
- Each car's original schedules are saved on the first run and put back on stop, on a sign-in problem, or after 15 minutes without Tesla data.
- Overnight backup for a low car.
- `--dry-run`, `--once` and `--restore`, plus `signin.sh` for Rivian (with text code) and Tesla.
