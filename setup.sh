#!/bin/zsh
# One-time setup on the Mac that will run the service.
set -e
cd "${0:A:h}"
PY=${PYTHON:-python3}
[[ -d .venv ]] || $PY -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
[[ -f config.json ]] || cp config.example.json config.json
./signin.sh
echo
echo "Your vehicles (paste these into the \"vehicles\" list in config.json):"
.venv/bin/python solar_charger.py --list-vehicles
echo
echo "Now set home_location in config.json, then try: .venv/bin/python solar_charger.py --dry-run --once"
.venv/bin/python agents.py install menubar
echo "The menu bar app is running. Use its switch to turn solar charging on."
