#!/bin/zsh
# Rivian solar charger installer. Run it in Terminal on the Mac that stays home:
#
#   /bin/zsh -c "$(curl -fsSL https://raw.githubusercontent.com/RivianTrackr/rivian-solar-charger/main/install.sh)"
#
# Run it again any time to update. Your settings and sign-ins are kept.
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
if [[ $1 == --uninstall ]]; then
  cd "${0:A:h}"
  step "Removing the Rivian solar charger"
  .venv/bin/python agents.py uninstall service 2>/dev/null || true   # puts each car's own schedule back
  .venv/bin/python agents.py uninstall menubar 2>/dev/null || true
  ok "Stopped and removed from login items. Each car has its own charging schedule back."
  say "Your settings and sign-ins are still in $PWD. Delete that folder to remove everything."
  exit 0
fi

[[ $(uname) == Darwin ]] || fail "This runs on a Mac."

clear 2>/dev/null || true
say "${B}Rivian solar charger${N}"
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
  curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.tar.gz" | tar -xz --strip-components 1 -C "$DIR"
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
say "  to choose which cars charge from solar and when."
say
say "${D}To update later, run the same install command again.${N}"
say "${D}To remove it: $DIR/install.sh --uninstall${N}"
