"""Install or remove the launch agents (macOS login items run by launchd).

    python agents.py install service            # the charging service (the menu's switch does this)
    python agents.py install menubar            # the menu bar app on the Mac that runs the service
    python agents.py install menubar --remote HOST   # the menu bar app on another Mac, over SSH
    python agents.py install update             # installs new releases from GitHub, checked every 6 hours
    python agents.py uninstall service|menubar|update
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, ".venv", "bin", "python")
AGENTS = os.path.expanduser("~/Library/LaunchAgents")
SERVICE = "local.solar-charger"
MENUBAR = "local.solar-charger-menubar"
UPDATE = "local.solar-charger-update"


def plist(label: str, args: list[str], keep_alive: bool, log: str) -> dict:
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    return {"Label": label, "ProgramArguments": [PY, *args], "WorkingDirectory": HERE,
            "RunAtLoad": True, "KeepAlive": keep_alive, "ThrottleInterval": 60,
            "StandardOutPath": os.path.join(HERE, "logs", f"{log}.out"),
            "StandardErrorPath": os.path.join(HERE, "logs", f"{log}.err")}


def spec(kind: str, remote: str | None) -> tuple[str, dict]:
    if kind == "service":
        data = plist(SERVICE, [os.path.join(HERE, "solar_charger.py")], True, "launchd")
        data["ExitTimeOut"] = 60  # macOS allows 5 s by default, too short to put two cars' schedules back
        return SERVICE, data
    if kind == "menubar":
        label = MENUBAR + ("-remote" if remote else "")
        args = [os.path.join(HERE, "menubar.py")] + (["--remote", remote] if remote else [])
        return label, plist(label, args, False, "menubar")
    if kind == "update":
        data = plist(UPDATE, [os.path.join(HERE, "updater.py"), "--auto"], False, "update")
        data["StartInterval"] = 6 * 3600
        return UPDATE, data
    raise SystemExit(f"unknown agent {kind!r}: use service, menubar or update")


def launchctl(*args: str) -> int:
    return subprocess.run(["launchctl", *args], capture_output=True).returncode


def install(kind: str, remote: str | None = None) -> None:
    label, data = spec(kind, remote)
    path = os.path.join(AGENTS, f"{label}.plist")
    os.makedirs(AGENTS, exist_ok=True)
    launchctl("bootout", f"gui/{os.getuid()}/{label}")
    with open(path, "wb") as f:
        plistlib.dump(data, f)
    for attempt in range(75):  # a stopping service takes a moment to put the schedules back
        if not launchctl("bootstrap", f"gui/{os.getuid()}", path):
            break
        time.sleep(1)
    else:
        raise SystemExit(f"launchctl couldn't load {path}")
    print(f"installed {label}")


def uninstall(kind: str, remote: str | None = None) -> None:
    label, _ = spec(kind, remote)
    launchctl("bootout", f"gui/{os.getuid()}/{label}")
    path = os.path.join(AGENTS, f"{label}.plist")
    if os.path.exists(path):
        os.remove(path)
    print(f"removed {label}")


if __name__ == "__main__":
    a = sys.argv[1:]
    remote = a[a.index("--remote") + 1] if "--remote" in a else None
    if len(a) < 2 or a[0] not in ("install", "uninstall"):
        raise SystemExit(__doc__)
    (install if a[0] == "install" else uninstall)(a[1], remote)
