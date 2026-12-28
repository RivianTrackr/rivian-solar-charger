"""Install new releases from GitHub.

    python updater.py --check     # print the latest version
    python updater.py --auto      # what the update agent runs: install a newer release if
                                  # "auto_update" is on and no car is charging
    python updater.py --now       # install a newer release right away
    python updater.py --notes     # the versions and what a newer release brings, as JSON for the menu
    python updater.py --whats-new # what the installed version brought, as JSON for the menu

Only published releases of github.com/RivianTrackr/rivian-solar-charger are installed, over
HTTPS. Settings, sign-ins, logs and the Python environment are kept. A folder that is a git
checkout is left alone, since that's someone working on the code.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "RivianTrackr/rivian-solar-charger"
KEEP = {"config.json", ".secrets", ".venv", "logs", "state.json", "status.json", "update.json",
        "__pycache__"}
AGENTS = ["local.solar-charger", "local.solar-charger-menubar", "local.solar-charger-menubar-remote"]
CHARGING = {"solar", "backup"}
LOG = os.path.join(HERE, "logs", "update.log")


def log(msg: str) -> None:
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')} {msg}\n")
    print(msg)


def version_tuple(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in v.strip().lstrip("v").split("."))
    except ValueError:
        return (0,)


def current() -> str:
    try:
        with open(os.path.join(HERE, "version.py")) as f:
            return f.read().split('"')[1]
    except (OSError, IndexError):
        return "0"


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "solar-charger-updater",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def latest() -> str:
    """The latest published release's tag, like v1.0.0."""
    return json.loads(fetch(f"https://api.github.com/repos/{REPO}/releases/latest"))["tag_name"]


def is_newer(tag: str, have: str) -> bool:
    return version_tuple(tag) > version_tuple(have)


def changes(changelog: str, after: str, upto: str) -> str:
    """The parts of CHANGELOG.md newer than one version, up to and including another."""
    out, keep = [], False
    for line in changelog.splitlines():
        if line.startswith("## "):
            v = version_tuple(line[3:].split(" ")[0])
            keep = version_tuple(after) < v <= version_tuple(upto)
        if keep:
            out.append(line)
    return "\n".join(out).strip()


def whats_new(have: str) -> dict:
    """What the installed version brought, from the changelog that came with it."""
    with open(os.path.join(HERE, "CHANGELOG.md")) as f:
        text = f.read()
    older = [v for v in re.findall(r"^## (\S+)", text, re.M) if version_tuple(v) < version_tuple(have)]
    return {"installed": have, "notes": changes(text, older[0] if older else "0", have)}


def busy() -> str | None:
    """Why now is a bad time to restart the service, or None."""
    try:
        with open(os.path.join(HERE, "status.json")) as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    if s.get("mode") in CHARGING or any(c.get("charging") for c in s.get("cars") or []):
        return "a car is charging"
    return None


def auto_on() -> bool:
    try:
        with open(os.path.join(HERE, "config.json")) as f:
            return json.load(f).get("auto_update", True)
    except (OSError, ValueError):
        return True


def copy_release(src: str, dest: str) -> list[str]:
    """Copy a release's files over dest, keeping settings and sign-ins. Returns what changed."""
    changed = []
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if rel == ".":
            dirs[:] = [d for d in dirs if d not in KEEP]
            files = [f for f in files if f not in KEEP]
        os.makedirs(os.path.join(dest, rel), exist_ok=True)
        for name in files:
            a, b = os.path.join(root, name), os.path.normpath(os.path.join(dest, rel, name))
            new = open(a, "rb").read()
            if os.path.exists(b) and open(b, "rb").read() == new:
                continue
            tmp = b + ".new"
            with open(tmp, "wb") as f:
                f.write(new)
            shutil.copymode(a, tmp)
            os.replace(tmp, b)
            changed.append(os.path.normpath(os.path.join(rel, name)))
    return changed


def install(tag: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, "release.tar.gz")
        with open(archive, "wb") as f:
            f.write(fetch(f"https://codeload.github.com/{REPO}/tar.gz/refs/tags/{tag}"))
        out = os.path.join(tmp, "x")
        with tarfile.open(archive) as t:
            t.extractall(out, filter="data")  # refuses paths outside out, links, devices
        (top,) = os.listdir(out)
        src = os.path.join(out, top)
        if not os.path.exists(os.path.join(src, "solar_charger.py")):
            raise RuntimeError("the download doesn't look like Solar Charger for Rivian")
        changed = copy_release(src, HERE)
    log(f"installed {tag}: {len(changed)} files changed")
    if "requirements.txt" in changed:
        service_mac = os.path.exists(os.path.expanduser(f"~/Library/LaunchAgents/{AGENTS[0]}.plist"))
        reqs = os.path.join(HERE, "requirements.txt")
        pkgs = ["-r", reqs] if service_mac else [  # a menu-only Mac needs just the menu's parts
            line.strip() for line in open(reqs) if line.strip().startswith("pyobjc")]
        r = subprocess.run([os.path.join(HERE, ".venv", "bin", "python"), "-m", "pip", "install",
                            "--quiet", *pkgs], capture_output=True, text=True)
        log("updated Python packages" if r.returncode == 0 else f"pip failed: {r.stderr[-300:]}")
    tell_about(None)
    notify(f"Updated to {tag.lstrip('v')}. See what's new in Settings, under Advanced.")
    try:
        os.setsid()  # when the menu started this, restarting the menu mustn't stop it halfway
    except OSError:
        pass
    uid = os.getuid()
    for label in AGENTS:
        if subprocess.run(["launchctl", "print", f"gui/{uid}/{label}"], capture_output=True).returncode == 0:
            if label == AGENTS[0]:  # installed again, so changes to its login item arrive too
                cmd = [os.path.join(HERE, ".venv", "bin", "python"), os.path.join(HERE, "agents.py"),
                       "install", "service"]
            else:
                cmd = ["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"]
            subprocess.run(cmd, capture_output=True)


def notify(text: str) -> None:
    subprocess.run(["osascript", "-e", f'display notification "{text}" with title "Solar Charger for Rivian"'],
                   capture_output=True, timeout=10)


def tell_about(new: str | None) -> None:
    """With automatic installs off: one notification per new version, and update.json, which has
    the menu offer it until it's installed. None clears it."""
    path = os.path.join(HERE, "update.json")
    try:
        with open(path) as f:
            told = json.load(f).get("available")
    except (OSError, ValueError, AttributeError):
        told = None
    if new is None:
        if os.path.exists(path):
            os.remove(path)
    elif new != told:
        with open(path, "w") as f:
            json.dump({"available": new}, f)
        notify(f"Version {new} is available. Install it from the menu bar.")


def main(args: list[str]) -> int:
    have = current()
    if "--whats-new" in args:
        print(json.dumps(whats_new(have)))
        return 0
    if os.path.isdir(os.path.join(HERE, ".git")) and "--force" not in args:
        print(f"{HERE} is a git checkout, so it isn't updated from releases. Use git pull.")
        return 0
    try:
        tag = latest()
    except Exception as e:  # offline, GitHub down, rate limited: try again next time
        log(f"couldn't check for updates: {e}")
        return 1
    if "--notes" in args:
        new = tag.lstrip("v")
        try:
            text = fetch(f"https://raw.githubusercontent.com/{REPO}/{tag}/CHANGELOG.md").decode()
            notes = changes(text, have, new)
        except Exception:  # the update matters more than its notes
            notes = ""
        print(json.dumps({"installed": have, "latest": new, "notes": notes}))
        return 0
    if "--check" in args:
        print(f"installed {have}, latest {tag.lstrip('v')}")
        return 0
    if not is_newer(tag, have):
        tell_about(None)
        return 0
    if "--auto" in args:
        if not auto_on():
            tell_about(tag.lstrip("v"))
            return 0
        why = busy()
        if why:
            log(f"{tag} is ready, waiting: {why}")
            return 0
    try:
        install(tag)
    except Exception as e:
        log(f"update to {tag} failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
