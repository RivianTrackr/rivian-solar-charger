# Changelog

New features get a minor version (1.1.0). Fixes and polish get a patch version (1.0.1).

## 1.2.6 (2026-12-31)

### Fixed
- **Charging starts at sunset.** Each hour of the sun forecast was counted an hour late, so a plugged-in car could wait up to an hour after sunset before charging to its limit. The hours of sun left and the best hours of the day in the menu are now right too.

## 1.2.5 (2026-12-29)

Includes everything from 1.2.2, 1.2.3 and 1.2.4.

### Changed
- **One choice for after sunset.** Settings now asks how to charge your cars after sunset: **To their limit**, **Only if they're low** or **Not at all**. It replaces two switches that overlapped, and you only see the settings that go with your choice.
- **Pick where a top-up stops.** With **Only if they're low**, **Charge it to** sets how far a low car charges overnight. It starts at 5% above the low level, as before.

### Fixed
- **A low car no longer stays low all night.** With charging to the limit turned off, the overnight top-up didn't run. Now it does, unless you pick **Not at all**.
- **Clearer at night.** After sunset the menu said it was waiting for the Powerwalls to reach 95%, even with a sunny day ahead. Now it says it's waiting for the sun, and shows the level that will start charging tomorrow. If a low car is getting a top-up tonight, it says when.

## 1.2.1 (2026-12-28)

### Added
- **New version alerts.** If you've turned off automatic installs, you now get a notification for each new version, and the menu offers it until you install it.

## 1.2.0 (2026-12-28)

### Changed
- **Bright but cloudy days.** Before charging from the grid during the day, it now checks what your panels really make. The forecast only counts direct sunshine, so a cloudy day with good solar looked like no sun at all. While the panels make 2 kW or more, the car waits for the sun. Passing clouds don't switch it back and forth.

## 1.1.0 (2026-12-28)

### Added
- **What's new.** Check Now shows what an update brings before you install it, and Settings has a What's New button for the version you have.

## 1.0.4 (2026-12-28)

### Fixed
- Switching off, updating and uninstalling now wait until every car has its own schedule back. macOS could stop the app after 5 seconds, before the last car was done.
- If that still gets cut short, for example by a crash, the app sets the schedules again the next time it starts.
- The uninstaller checks that every car and Powerwall has its own settings back, and tells you if one doesn't.

## 1.0.3 (2026-12-28)

### Fixed
- The installer's Rivian sign-in stopped with an error before you could type your email, so a new install couldn't finish. Signing in again from Settings had the same problem.
- Uninstalling stopped with an error before it asked about deleting the folder with your settings and sign-ins.
- The one-line uninstall no longer offers to delete a copy of the code when you run it from inside that copy.

## 1.0.1 (2026-12-27)

Changes so it works in more homes, not just the one it was built in.

### Added
- **Wait for a cheaper rate.** If your power costs more in the evening, pick a time in Settings under Sun & Night and grid charging holds off until then.
- **Works on a laptop.** It keeps the Mac awake while it's on and plugged in. If the Mac sleeps anyway, your cars and Powerwalls get their own settings back first, and it picks up again when the Mac wakes.

### Changed
- After a grid charge, the Powerwalls go back to the mode and grid charging setting you had. Before, they always went to Self-Powered with grid charging on.
- A car charging away from home is left alone. It no longer holds your Powerwalls or counts toward today's energy, and the menu says it's away.
- The activity log leaves out your home's location, serial numbers and email, so it's safe to share.

### Fixed
- An R2 no longer shows as plugged in when it isn't. Its cable is now read from Rivian's live data stream, since an R2 doesn't report it the way an R1 does.
- If a command to the Powerwalls fails, for example when the internet drops, it's sent again every minute until Tesla accepts it. Before, a failed one could count as done, so the Powerwalls could feed the car overnight or stay in Backup-only.
- Charging schedules are set for your home's address from Tesla. With only a city in Settings and no saved schedule in the Rivian app, they pointed at the middle of the city.
- Uninstalling waits until the Powerwalls are back to your settings, and says so if Tesla can't be reached.

## 1.0.0 (2026-12-21)

The first public release.

### Charging from the sun
- Every minute it reads your solar, home use and Powerwall level from Tesla, and each car's battery and charge limit from Rivian.
- Once the Powerwalls are full enough (95% by default), the extra solar goes to the car. Charging speed follows the extra power, from 8 to 48 A, and steps down when a cloud passes.
- It works through each car's own charging schedule in the Rivian app, so there's nothing to install on the car or the Wall Charger.
- Two cars on one Wall Charger take turns. The emptier car goes first and the other shows as next up.
- A car that isn't plugged in is left alone. A car you switch off in Settings keeps Rivian's own schedule, such as clean energy charging.

### Sun forecast and overnight charging
- A free sun forecast from Open-Meteo. On a sunny day charging starts at a lower Powerwall level, since the Powerwalls will fill anyway.
- When no more sun is expected today, each car charges to its limit after sunset, so it's ready in the morning.
- That overnight charge comes from the grid, not the Powerwalls. They switch to Backup-only while the car charges and go back to normal afterward.
- During a grid outage charging pauses, so the Powerwalls are kept for the house.

### Safe by default
- Each car's original charging schedule is saved first and put back when you turn it off, when a sign-in expires, or when anything goes wrong.
- Restore original schedules any time from Settings or with `--restore`.
- Sign-ins happen in Terminal, so your passwords never go through the app. Only the session tokens are kept, on your Mac, readable by your user only.
- `--dry-run` shows what it would do without changing anything.

### The Mac app
- A menu bar icon that shows what's going on at a glance: off, waiting, charging or a problem.
- Click it for a popover that follows light and dark mode, with a sky card (a sunny sky by day, stars at night) showing each car's battery, limit and finish time. Tiles show solar, Powerwalls and home power, plus the sun hour by hour and today's energy from the sun and the grid in miles.
- Settings in the System Settings style, with four tabs:
  - Charging: Powerwall levels, charging speed and which cars charge from solar.
  - Sun & Night: forecast and overnight options.
  - Home: your location and the Rivian and Tesla sign-ins.
  - Advanced: updates, the activity log and Restore.
- A notification when a sign-in expires, and a Sign in again button in the popover.
- A second Mac can show the same menu over SSH.
- An About window and an app icon, with layers ready for Apple's Icon Composer.

### Install, update and remove
- A one-line installer walks you through setup in plain language. It sets up Python (no admin password), signs in to Rivian and Tesla, finds your home from a city or ZIP code, starts the menu bar app and runs a read-only check.
- New releases install by themselves, checked every 6 hours and only while no car is charging. You can turn that off or check now in Settings.
- A one-line uninstall gives each car its own schedule back, returns the Powerwalls to normal and removes everything.
