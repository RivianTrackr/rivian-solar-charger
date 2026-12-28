#!/bin/zsh
# Solar Charger for Rivian installer. Run it in Terminal on the Mac that stays home:
#
#   /bin/zsh -c "$(curl -fsSL https://raw.githubusercontent.com/RivianTrackr/rivian-solar-charger/main/install.sh)"
#
# New releases install by themselves (Settings > Advanced > Updates). Running this again also
# updates, and keeps your settings and sign-ins.
# To remove it:  ~/solar-charger/install.sh --uninstall
#
# Nothing here needs an administrator password. Passwords you type stay in this window:
# only the session tokens Rivian and Tesla hand back are saved, in the .secrets folder.

set -e
REPO="RivianTrackr/rivian-solar-charger"
DIR="${SOLAR_CHARGER_DIR:-$HOME/solar-charger}"
B=$'\e[1m'; D=$'\e[2m'; G=$'\e[32m'; R=$'\e[31m'; N=$'\e[0m'

say()  { print -r -- "$*"; }
step() { print; print -r -- "${B}$1${N}"; }
ok()   { print -r -- "${G}✓${N} $*"; }
fail() { print -r -- "${R}$*${N}"; exit 1; }
ask()  {  # ask "Question" default(y/n) -> returns 0 for yes
  local a hint="[Y/n]"; [[ $2 == n ]] && hint="[y/N]"
  read "a?$1 $hint " </dev/tty
  [[ -z $a ]] && a=$2
  [[ $a == [Yy]* ]]
}
pause() { read "?${D}Press Return to continue.${N} " </dev/tty; }

# ---------- uninstall ----------
# Works from the app folder or straight from GitHub:
#   /bin/zsh -c "$(curl -fsSL https://raw.githubusercontent.com/RivianTrackr/rivian-solar-charger/main/install.sh)" - --uninstall
if [[ $1 == --uninstall ]]; then
  # only when this script is a file: straight from GitHub, $0 is no path and would mean the current folder
  [[ -f $0 && -f "${0:A:h}/solar_charger.py" ]] && DIR="${0:A:h}"
  step "Removing Solar Charger for Rivian"
  U="gui/$(id -u)"
  # Stopping the service gives each car its own charging schedule back and returns the
  # Powerwalls to their normal settings. Give it time to finish.
  was_on=
  if launchctl print "$U/local.solar-charger" >/dev/null 2>&1; then
    was_on=1
    say "Giving your cars and Powerwalls their own settings back…"
    launchctl bootout "$U/local.solar-charger" 2>/dev/null || true
    for i in {1..65}; do launchctl print "$U/local.solar-charger" >/dev/null 2>&1 || break; sleep 1; done
  fi
  # state.json still lists a schedule when the service was cut short or couldn't reach Rivian
  unfinished() { [[ -f "$DIR/.secrets/powerwall_hold.json" ]] || grep -qsE '"kind": "(charge|idle|restoring)"' "$DIR/state.json"; }
  if unfinished; then
    was_on=1
    (cd "$DIR" && .venv/bin/python solar_charger.py --restore >/dev/null 2>&1) || true
  fi
  if unfinished; then
    say "${R}Couldn't give every car and Powerwall its own settings back.${N} Check your internet and try again."
    ask "Remove the app anyway? You'd have to check their settings in the Rivian and Tesla apps." n || exit 1
  elif [[ -n $was_on ]]; then
    ok "Charging stopped. Each car has its own Rivian schedule back."
  fi
  for label in local.solar-charger local.solar-charger-menubar local.solar-charger-menubar-remote local.solar-charger-update; do
    launchctl bootout "$U/$label" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$label.plist"
  done
  rm -rf "$HOME/Library/Caches/solar-charger" "$HOME/Library/Application Support/solar-charger" \
         "$HOME"/Library/Logs/solar-charger-*.log(N)  # (N): fine when there are none
  ok "Removed the menu bar icon and login items."
  if [[ -d $DIR ]]; then
    if ask "Also delete $DIR, with your settings and sign-ins?" y; then
      rm -rf "$DIR"
      ok "Deleted $DIR."
    else
      say "Kept $DIR. Delete that folder any time to remove the rest."
    fi
  fi
  say
  say "If you turned off smart charging in the Rivian app for this, you can turn it back on."
  exit 0
fi

[[ $(uname) == Darwin ]] || fail "This runs on a Mac."

clear 2>/dev/null || true
say "${B}Solar Charger for Rivian${N}"
say
say "This charges your Rivian from extra Tesla solar, and fills it up after sunset"
say "when the sun won't. It runs on this Mac, so pick a Mac that stays on at home."
say
say "You'll need:"
say "  • your Rivian account email and password (and your phone for a text code)"
say "  • your Tesla account email (you'll sign in to Tesla in your browser)"
say "  • about 5 minutes"
say
say "${D}This is an unofficial tool, not made by Rivian or Tesla. It uses their app APIs,${N}"
say "${D}which can change. When anything goes wrong it puts each car's own schedule back.${N}"
say
ask "Ready to start?" y || exit 0

# ---------- 1. files ----------
step "1 of 6  Getting the app"
if [[ -f "${0:A:h}/solar_charger.py" && "${0:A:h}" != "$DIR" && -z $SOLAR_CHARGER_DIR ]]; then
  DIR="${0:A:h}"   # run from a downloaded copy: install right there
else
  mkdir -p "$DIR"
  # the latest release, or main if GitHub's API can't be reached
  TAG=$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
        | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  REF=${TAG:+refs/tags/$TAG}
  curl -fsSL "https://codeload.github.com/$REPO/tar.gz/${REF:-refs/heads/main}" | tar -xz --strip-components 1 -C "$DIR"
fi
cd "$DIR"
chmod +x install.sh signin.sh
ok "Installed in $DIR"

# ---------- 2. Python ----------
step "2 of 6  Setting up Python"
PY=""
for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
  if [[ -x $p ]] && $p -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY=$p; break; fi
done
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  rm -rf .venv
  if [[ -n $PY ]]; then
    $PY -m venv .venv
  else
    say "This Mac doesn't have a recent Python. The installer can fetch one with uv,"
    say "a free tool from Astral that keeps it inside your home folder (no admin password)."
    ask "Download uv and Python now?" y || fail "Install Python 3.11 or newer from python.org, then run this again."
    UV=$HOME/.local/bin/uv
    [[ -x $UV ]] || curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh >/dev/null
    $UV venv --quiet --seed --python 3.12 .venv
  fi
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
ok "Python is ready."

[[ -f config.json ]] || cp config.example.json config.json
chmod 600 config.json

# ---------- 3. Rivian ----------
step "3 of 6  Sign in to Rivian"
if [[ -f .secrets/rivian.json ]] && ! ask "You're already signed in to Rivian. Sign in again?" n; then
  .venv/bin/python solar_charger.py --add-vehicles || true
else
  say "Type your Rivian email and password. The password stays hidden as you type."
  say "Rivian then texts you a code."
  until ./signin.sh rivian </dev/tty; do
    ask "That didn't work. Try again?" y || fail "Run this installer again when you're ready."
  done
fi
ok "Rivian is connected."

# ---------- 4. Tesla ----------
step "4 of 6  Sign in to Tesla"
if [[ -f .secrets/.pypowerwall.auth ]] && ! ask "You're already signed in to Tesla. Sign in again?" n; then
  :
else
  say "Next you'll sign in to Tesla in your web browser:"
  say "  1. Type your Tesla account email below."
  say "  2. Copy the link it shows into your browser, and sign in to Tesla."
  say "  3. You'll land on a page that says ${B}Page Not Found${N}. That's expected."
  say "     Copy that page's whole address from the address bar, and paste it back here."
  pause
  until ./signin.sh tesla </dev/tty; do
    ask "That didn't work. Try again?" y || fail "Run this installer again when you're ready."
  done
fi
ok "Tesla is connected."

# ---------- 5. home ----------
step "5 of 6  Your home"
say "The sun forecast needs to know roughly where you live. A city or ZIP code is enough."
lat=$(.venv/bin/python -c 'import json; print(json.load(open("config.json"))["home_location"]["latitude"])')
if [[ $lat != 0.0 && $lat != 0 ]] && ! ask "Your home is already set. Change it?" n; then
  :
else
  until read "place?City or ZIP code: " </dev/tty && .venv/bin/python solar_charger.py --set-home "$place"; do :; done
fi
ok "Home is set."

# ---------- 6. menu bar ----------
step "6 of 6  Starting the menu bar app"
.venv/bin/python agents.py install menubar >/dev/null
.venv/bin/python agents.py install update >/dev/null
ok "Look for the sun icon at the top right of your screen."

say
say "${B}Checking that everything talks to each other…${N}"
.venv/bin/python solar_charger.py --dry-run --once >/dev/null 2>&1 || true
reading=$(grep -E "INFO solar " logs/solar-charger.log 2>/dev/null | tail -1 | sed -E 's/^.* INFO //')
if [[ -n $reading ]]; then
  say "  $reading"
  ok "Readings look good. Nothing was changed on your cars."
else
  say "${R}Couldn't get a reading yet.${N} The log may say why: $DIR/logs/solar-charger.log"
fi

say
say "${B}Last steps, in the Rivian app${N}"
say "  For each car you'll charge this way, turn off ${B}Smart charging / clean energy${N}"
say "  for home, so the two don't fight."
say
say "${B}Then turn it on${N}"
say "  Click the sun icon in the menu bar and switch it on. Open ${B}Settings…${N} there"
say "  to choose which cars charge from solar and when. If your electricity costs more in"
say "  the evening, turn on ${B}Wait for a cheaper rate${N} under Sun & Night."
say
say "${B}On a laptop${N}"
say "  Keep it plugged in with the lid open. It can't charge from solar while the Mac sleeps."
say
say "${D}New versions install by themselves when no car is charging. Turn that off in Settings.${N}"
say "${D}To remove it: $DIR/install.sh --uninstall${N}"
