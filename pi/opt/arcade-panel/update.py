"""Updates from the project's GitHub releases, shared by control.py (Admin Panel > System) and the RetroPie menu entry.

A release is a ZIP made with `git archive` (see the README): one top folder holding install.sh and pi/. Its
VERSION file gets the release's tag while the ZIP is made (export-subst in .gitattributes); a copy deployed
from a working tree keeps the placeholder and counts as a development version.

An update unpacks the ZIP and runs its install.sh in a systemd service of its own (arcade-panel-update), so it
carries on while install.sh restarts the panel. Works with Python 3.7 (RetroPie 4.8) and later."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import zipfile

REPO = "strajk-/RetroPie-Web"
VERSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
STATE = os.environ.get("STATE_DIRECTORY", "/var/lib/arcade-panel")
WORK = os.path.join(STATE, "update")            # the downloaded ZIP and what it unpacks to
LOG = os.path.join(STATE, "update.log")         # install.sh's output
RESULT = os.path.join(STATE, "update.result")   # its exit code, once it ends
PROGRESS = os.path.join(STATE, "update.progress")  # "PERCENT<tab>WHAT", written by install.sh as it goes
STARTED = os.path.join(STATE, "update.started")    # when it started (seconds since the epoch)
SNAP = os.path.join(STATE, "rollback")             # the previous version, saved by install.sh before it replaced it
INSTALLED = os.path.join(STATE, "installed")       # the installed release itself, for Repair
ROLLED_BACK = os.path.join(STATE, "update.rollback")   # "WHY<tab>VERSION" after the previous version was put back
RECOVER = "/usr/local/sbin/arcade-panel-recover"
UNIT = "arcade-panel-update"
MAX_ZIP = 64 << 20
MAX_UNPACKED = 128 << 20
ASSET_RE = re.compile(r"RetroPie-Web-.*\.zip")
AGENT = {"User-Agent": "RetroPie-Web", "Accept": "application/vnd.github+json"}


def _setting(name, path="/etc/default/arcade-panel"):
    """A machine setting: from the environment (the panel's service), else from the settings file (the menu
    entry, which runs through sudo)."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key == name and value:
                    return value.strip().strip('"\'')
    except OSError:
        pass
    return None


# Where releases come from: GitHub, or for testing any URL that answers the same way (ARCADE_RELEASES_URL).
RELEASES_URL = _setting("ARCADE_RELEASES_URL") or "https://api.github.com/repos/%s/releases/latest" % REPO


class UpdateError(Exception):
    def __init__(self, message, offline=False):
        super().__init__(message)
        self.offline = offline            # the arcade could not reach GitHub


def installed():
    """The installed version (a tag such as v1.0.1, or v1.0.1-3-gabc1234 between releases), or None for a
    development version."""
    try:
        with open(VERSION_FILE) as f:
            v = f.read().strip()
    except OSError:
        return None
    return None if not v or v.startswith("$Format") else v


def version_key(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-(\d+)-g[0-9a-f]+)?", v or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def is_newer(candidate, current):
    """True when the release `candidate` is newer than `current` (a development version counts as older)."""
    a, b = version_key(candidate), version_key(current)
    return a is not None and (b is None or a > b)


def latest(timeout=10):
    """The newest release on GitHub: tag, name, notes, page and its ZIP (url, name, sha256 digest, size)."""
    req = urllib.request.Request(RELEASES_URL, headers=AGENT)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode())
    except OSError as e:
        raise UpdateError("The arcade could not reach GitHub (%s)." % getattr(e, "reason", e), offline=True)
    asset = next((a for a in d.get("assets", []) if ASSET_RE.fullmatch(a.get("name", ""))), None)
    return {"tag": d.get("tag_name"), "name": d.get("name") or d.get("tag_name"), "notes": d.get("body") or "",
            "page": d.get("html_url"), "zip": asset and asset.get("browser_download_url"),
            "zipName": asset and asset.get("name"), "digest": asset and asset.get("digest"),
            "size": asset and asset.get("size")}


def check_digest(sha256_hex, digest):
    """digest is GitHub's "sha256:<hex>" for the release ZIP; without one there is nothing to compare."""
    if digest and digest.startswith("sha256:") and digest[7:].lower() != sha256_hex:
        raise UpdateError("The file does not match the release on GitHub (its fingerprint differs).")


def save(chunks, digest=None):
    """Write a ZIP from an iterable of byte chunks into WORK, checking size and fingerprint; returns its path."""
    if running():                         # WORK holds the files of the running install
        raise UpdateError("An update is already running.")
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK, mode=0o700)
    path = os.path.join(WORK, "release.zip")
    h, n = hashlib.sha256(), 0
    with open(path, "wb") as f:
        for chunk in chunks:
            n += len(chunk)
            if n > MAX_ZIP:
                raise UpdateError("That file is too big to be a RetroPie-Web release.")
            h.update(chunk)
            f.write(chunk)
    check_digest(h.hexdigest(), digest)
    return path


def download(release, timeout=60, progress=None):
    """Download the release's ZIP (from latest()) into WORK; returns its path. progress(done, total) is called as
    the bytes arrive (total 0 when unknown)."""
    if not release.get("zip"):
        raise UpdateError("The release on GitHub has no RetroPie-Web ZIP.")
    req = urllib.request.Request(release["zip"], headers={"User-Agent": AGENT["User-Agent"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            total = int(r.headers.get("Content-Length") or release.get("size") or 0)

            def chunks():
                done = 0
                if progress:
                    progress(0, total)
                for chunk in iter(lambda: r.read(1 << 16), b""):
                    done += len(chunk)
                    if progress:
                        progress(done, total)
                    yield chunk
            return save(chunks(), release.get("digest"))
    except OSError as e:
        raise UpdateError("The arcade could not download the release (%s)." % getattr(e, "reason", e), offline=True)


def unpack(zip_path):
    """Unpack a release ZIP next to it; returns the folder holding install.sh."""
    if running():                         # its files are in use: never unpack over a running install
        raise UpdateError("An update is already running.")
    dest = os.path.join(WORK, "release")
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise UpdateError("That file is too big to be a RetroPie-Web release.")
            names = [i.filename for i in infos]
            tops = {n.split("/", 1)[0] for n in names}
            top = tops.pop() if len(tops) == 1 else None
            bad = [n for n in names if n.startswith("/") or "\\" in n or ".." in n.split("/")]
            if not top or bad or top + "/install.sh" not in names or top + "/pi/opt/arcade-panel/control.py" not in names:
                raise UpdateError("That is not a RetroPie-Web release ZIP.")
            z.extractall(dest)
    except zipfile.BadZipFile:
        raise UpdateError("That is not a ZIP file.")
    return os.path.join(dest, top)


def version_of(folder):
    try:
        with open(os.path.join(folder, "pi", "opt", "arcade-panel", "VERSION")) as f:
            v = f.read().strip()
    except OSError:
        return None
    return None if not v or v.startswith("$Format") else v


def running():
    r = subprocess.run(["systemctl", "is-active", UNIT + ".service"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, universal_newlines=True)
    return r.stdout.strip() in ("active", "activating", "deactivating")


def start(folder):
    """Run the release's install.sh in its own systemd service; its output goes to LOG, its exit code to RESULT."""
    _run_unit(folder, "bash ./install.sh --here --yes", "RetroPie-Web update")


def start_repair():
    """Install the installed release again, from the copy install.sh keeps (repairable() tells whether there is one)."""
    if not repairable():
        raise UpdateError("There is no copy of the installed version to repair from.")
    _run_unit(INSTALLED, "bash ./install.sh --here --yes", "RetroPie-Web repair")


def start_rollback():
    """Put back the previous version (previous() tells whether there is one)."""
    if previous() is None:
        raise UpdateError("There is no previous version to put back.")
    _run_unit("/", RECOVER + " --previous", "RetroPie-Web: putting back the previous version")


def previous():
    """The version an update replaced and can be put back: its tag, "" for a development version, None for none."""
    if not os.path.exists(os.path.join(SNAP, "restore.sh")):
        return None
    try:
        with open(os.path.join(SNAP, "version")) as f:
            return f.read().strip()
    except OSError:
        return ""


def interrupted():
    """An update was cut off and nothing put the previous version back yet (until the next start-up does)."""
    return os.path.exists(os.path.join(SNAP, "PENDING")) and not running()


def repairable():
    """The installed release's version when a copy of it is kept for Repair ("" for a development version), else None."""
    if not os.path.exists(os.path.join(INSTALLED, "install.sh")):
        return None
    return version_of(INSTALLED) or ""


def rolled_back():
    """The last time the previous version was put back: {"why": failed|boot|manual, "version", "age" in seconds},
    or None."""
    try:
        with open(ROLLED_BACK) as f:
            why, _, version = f.readline().rstrip("\n").partition("\t")
        return {"why": why, "version": version, "age": max(0, int(time.time() - os.path.getmtime(ROLLED_BACK)))}
    except OSError:
        return None


def _run_unit(folder, command, description):
    if running():
        raise UpdateError("An update is already running.")
    for f in (LOG, RESULT, PROGRESS, ROLLED_BACK):
        try:
            os.remove(f)
        except OSError:
            pass
    with open(STARTED, "w") as f:
        f.write("%.0f\n" % time.time())
    subprocess.run(["systemctl", "reset-failed", UNIT + ".service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = subprocess.run(["systemd-run", "--unit=" + UNIT, "--collect", "--quiet",
                        "--property=WorkingDirectory=" + folder, "--description=" + description,
                        "--setenv=ARCADE_PANEL_PROGRESS=" + PROGRESS,
                        "/bin/bash", "-c", command + ' > "$1" 2>&1; echo $? > "$2"', "update", LOG, RESULT],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=30)
    if r.returncode:
        raise UpdateError("The update could not start: " + (r.stdout.strip() or "systemd-run failed") + ".")


def status(lines=14):
    """Whether an update runs, how the last one ended (exit code or None), where it is (percent and what it does,
    from install.sh; None from an install.sh without progress), how long it took so far, and the end of its output."""
    out = {"running": running(), "result": None, "log": "", "percent": None, "doing": None, "elapsed": None,
           "rolledBack": rolled_back()}
    try:
        with open(RESULT) as f:
            out["result"] = int(f.read().strip())
    except (OSError, ValueError):
        pass
    try:
        with open(PROGRESS) as f:
            pct, _, doing = f.readline().rstrip("\n").partition("\t")
        out["percent"], out["doing"] = max(0, min(100, int(pct))), doing
    except (OSError, ValueError):
        pass
    try:
        with open(STARTED) as f:
            started = float(f.read().strip())
        end = time.time() if out["running"] or out["result"] is None else os.path.getmtime(RESULT)
        out["elapsed"] = max(0, int(end - started))
    except (OSError, ValueError):
        pass
    try:
        with open(LOG, errors="replace") as f:
            out["log"] = "".join(f.readlines()[-lines:])
    except OSError:
        pass
    return out
