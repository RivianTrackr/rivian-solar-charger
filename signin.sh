#!/bin/zsh
# Sign in to Rivian and/or Tesla: ./signin.sh [rivian|tesla]  (no argument: both)
# Passwords stay in this window and are never saved; only session tokens go in .secrets/.
cd "${0:A:h}"; mkdir -p .secrets; chmod 700 .secrets
which=${1:-both}

if [[ $which == rivian || $which == both ]]; then
  # the script comes in on 3, so the keyboard stays free for the email and the text code
  .venv/bin/python /dev/fd/3 3<<'PY'
import asyncio, getpass, json, os
from rivian import Rivian
async def main():
    email = input("Rivian email: ").strip()
    pw = getpass.getpass("Rivian password (hidden): ")
    async with Rivian() as r:
        await r.create_csrf_token(); await r.authenticate(email, pw)
        if r.otp_needed:
            await r.validate_otp(email, input("Text code from Rivian: ").strip())
        d = {"csrf_token": r._csrf_token, "app_session_token": r._app_session_token,
             "user_session_token": r.user_session_token}
    fd = os.open(".secrets/rivian.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f: json.dump(d, f)
    print("Rivian signed in.")
asyncio.run(main())
PY
  [[ $? == 0 ]] || exit 1
  .venv/bin/python solar_charger.py --add-vehicles || exit 1
fi

if [[ $which == tesla || $which == both ]]; then
  current=$(cat .secrets/tesla_email 2>/dev/null)
  read "temail?Tesla account email${current:+ [$current]}: "
  temail=${temail:-$current}
  print -r -- "$temail" > .secrets/tesla_email; chmod 600 .secrets/tesla_email
  before=$(stat -f %m .secrets/.pypowerwall.auth 2>/dev/null)
  PW_AUTH_PATH="$PWD/.secrets" .venv/bin/python -m pypowerwall setup -cloud -email "$temail"
  after=$(stat -f %m .secrets/.pypowerwall.auth 2>/dev/null)
  [[ -n $after && $after != $before ]] || { echo "Tesla sign-in didn't finish."; exit 1; }
fi

if [[ -n $SOLAR_SIGNIN_WINDOW ]]; then
  echo; read "?Done. Press Return to close this window. "
fi
