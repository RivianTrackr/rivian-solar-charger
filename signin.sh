#!/bin/zsh
# Sign in again to Rivian or Tesla. Passwords stay in this window and are never saved.
cd "${0:A:h}"; mkdir -p .secrets; chmod 700 .secrets
.venv/bin/python - <<'PY'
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
read "ans?Sign in to Tesla too? [y/N] "
if [[ $ans == [yY] ]]; then
  read "temail?Tesla account email: "
  print -r -- "$temail" > .secrets/tesla_email; chmod 600 .secrets/tesla_email
  PW_AUTH_PATH="$PWD/.secrets" .venv/bin/python -m pypowerwall setup -cloud -email "$temail"
fi
