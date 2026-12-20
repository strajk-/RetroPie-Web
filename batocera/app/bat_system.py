"""Batocera: the system group of arcade_platform.INTERFACE (paths, hints, addresses, the stream server, update
jobs, power, QR codes, sound).

Everything of the panel lives under BASE (/userdata/system/retropie-web, on ext4: it survives reboots and Batocera
upgrades, while /var and /etc are in RAM). etc/env.sh sets ARCADE_BASE and the STATE_DIRECTORY / ARCADE_*_FILE
variables the callers read first; the constants here are what they fall back to. bin/retropie-web is the
supervisor that runs control.py, MediaMTX and Caddy (the service /userdata/system/services/retropie_web starts it).

There is no systemd on Batocera: an update runs as a job in a session of its own (setsid), so restarting the
panel's service halfway does not end it, and it holds a lock file while it runs (flock), which tells the panel
that it runs, whatever happened to the panel meanwhile. A reboot ends both; a cut-off update is then put back by
the service's next start (state/rollback/PENDING)."""
import asyncio
import errno
import fcntl
import logging
import os
import subprocess
import time

BASE = os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web")
ARCADE_USER = "root"                       # EmulationStation, the emulators and PipeWire all run as root
STATE_DIR = os.path.join(BASE, "state")
LOGIN_FILE = os.path.join(BASE, "state", "login")
DEVICES_FILE = os.path.join(BASE, "state", "devices")
SETTINGS_FILE = os.path.join(BASE, "state", "settings")
LIBRARY_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bat_library.py")
HINTS = {"log": "/userdata/system/logs/retropie-web.log",
         "passwd": os.path.join(BASE, "bin", "arcade-panel-passwd") + " USERNAME --admin"}
SUPERVISOR = os.path.join(BASE, "bin", "retropie-web")
RECOVER_CMD = [SUPERVISOR, "rollback"]     # runs state/rollback/restore.sh (made by batocera/install.sh)
SOUND_ENV = ["XDG_RUNTIME_DIR=/var/run", "LC_ALL=C"]   # PipeWire runs system-wide, its sockets in /var/run
COUNT_WAIT = 5.0       # seconds a game bat_outside started gets, once ended, for its play to be counted


def home():
    return "/userdata/system"


async def _run(argv, timeout):
    """(exit code, stdout, stderr) of a short command; (1, "", text) when it cannot run or takes too long."""
    try:
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as e:
        return 1, "", str(e)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 1, "", "%s did not finish within %d seconds" % (os.path.basename(argv[0]), timeout)
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace").strip()


async def ipv4_addresses():
    """The machine's IPv4 addresses, or None if they cannot be read. Batocera's hostname has no -I: they come from
    `ip -4 -o addr show scope global` ("2: eth0    inet 192.168.1.23/24 brd ... scope global eth0")."""
    rc, out, _ = await _run(["ip", "-4", "-o", "addr", "show", "scope", "global"], 5)
    if rc:
        return None
    found = set()
    for line in out.splitlines():
        parts = line.split()
        if "inet" in parts and parts.index("inet") + 1 < len(parts):
            found.add(parts[parts.index("inet") + 1].split("/")[0])
    return frozenset(found)


async def restart_stream_server():
    """Restart MediaMTX (and with it the capture): the supervisor ends it and starts it again at once."""
    rc, out, err = await _run(["/bin/bash", SUPERVISOR, "restart", "stream"], 30)
    return rc, (err or out).strip() if rc else ""


def _lock_path(name):
    return os.path.join(os.environ.get("STATE_DIRECTORY") or STATE_DIR, name + ".lock")


def job_running(name):
    """True while the job `name` runs: it holds a lock on its lock file for as long as it lives."""
    try:
        fd = os.open(_lock_path(name), os.O_RDONLY)
    except OSError:
        return False                       # no lock file: it never ran
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError as e:
        return e.errno in (errno.EWOULDBLOCK, errno.EAGAIN)
    finally:
        os.close(fd)                       # (closing it lets go of a lock taken just now)


def start_job(name, folder, command, description, env, log, result):
    """Run the shell command in folder as a job of its own: a new session (setsid), so a restart of the panel or
    its service does not end it, holding the lock that job_running() looks at (flock). Its output goes to the file
    `log`, its exit code to the file `result`. `description` is only for the log."""
    if job_running(name):
        raise RuntimeError("it runs already")
    lock = _lock_path(name)
    try:
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        with open(lock, "a"):
            pass
    except OSError as e:
        raise RuntimeError("its lock file cannot be made (%s)" % e)
    full_env = dict(os.environ)
    full_env.update(env or {})
    # (nothing of the job may keep a pipe to this process open: waiting for its end would wait for the job)
    try:
        r = subprocess.run(["setsid", "-f", "flock", "-n", lock, "/bin/bash", "-c",
                            command + ' > "$1" 2>&1; echo $? > "$2"', name, log, result],
                           cwd=folder, env=full_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(str(e))
    if r.returncode:
        raise RuntimeError("setsid failed (exit code %d)" % r.returncode)
    for _ in range(30):                    # setsid returns before the job holds its lock: until it does (or ended)
        if job_running(name) or os.path.exists(result):
            return
        time.sleep(0.1)


def release_problem(names, top):
    """An update ZIP from before the panel knew Batocera would run the RetroPie installer here and be rolled back
    with a confusing message: refuse it up front."""
    if top + "/batocera/install.sh" not in names:
        return "This release does not support Batocera."
    return None


def power_via_frontend(action, es_pid):
    """Reboot or power off through EmulationStation (GET /restart or /shutdown), as its own Quit menu does: it saves
    its data first. A game still running is ended first (ES would hold the request until the game ends). False
    when ES could not be asked: power_now follows then."""
    import es_api
    try:
        if es_api.running_game() is not None and not es_api.quit_game():
            return False
        (es_api.reboot if action == "reboot" else es_api.power_off)()
    except es_api.EsError:
        return False
    return True


def _end_game_without_es(action):
    """Before shutdown itself, while EmulationStation does not answer: a game that still runs (one started with ES
    away, bat_outside, or one ES started before it hung) is ended the clean way first, as batocera-es-swissknife
    would end it (the hotkey daemon's exit, so the emulator saves; ended by force when it does not close), and a
    game bat_outside started gets a moment for its runner to count the play. swissknife itself cannot be used
    then: it powers off only while ES runs, and would end the game and leave the machine on."""
    import bat_games
    if not bat_games.game_running():
        return
    import bat_outside
    what = "restart" if action == "reboot" else "shutdown"
    bat_games.log.info("ending the running game before the %s (EmulationStation does not answer)", what)
    if not bat_games._quit_running():
        bat_games.log.warning("the running game did not close: going on with the %s", what)
        return
    deadline = time.monotonic() + COUNT_WAIT
    while bat_outside.phase() == "running" and time.monotonic() < deadline:
        time.sleep(0.2)


async def power_now(action):
    """Reboot or power off at once. With EmulationStation up, batocera-es-swissknife does it (it ends a running game
    the clean way, so its saves are kept, and stops ES before the shutdown); without, shutdown itself, once a game
    that runs has been ended the same way (_end_game_without_es). Started in a session of its own, so the panel's
    service stopping on the way down cannot end it."""
    import es_api
    loop = asyncio.get_running_loop()
    try:
        es_up = await loop.run_in_executor(None, es_api.alive)
    except Exception:                      # noqa: BLE001  (only a hint which way to go)
        es_up = False
    if es_up:
        argv = ["batocera-es-swissknife", "--reboot" if action == "reboot" else "--shutdown"]
    else:
        try:
            await loop.run_in_executor(None, _end_game_without_es, action)
        except Exception:                  # noqa: BLE001  (never in the way of the power off)
            logging.getLogger("arcade-control").exception("ending the game before the %s", action)
        argv = ["shutdown", "-r", "now"] if action == "reboot" else ["shutdown", "-P", "-h", "now"]
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as e:
        return 1, str(e)
    return 0, ""


def _qr(url):
    import io
    import qrcode
    import qrcode.image.svg
    q = qrcode.QRCode(border=1, image_factory=qrcode.image.svg.SvgPathImage)
    q.add_data(url)
    q.make(fit=True)
    buf = io.BytesIO()
    q.make_image().save(buf)
    return buf.getvalue()


async def qr_svg(url):
    """The QR code as SVG, from the python qrcode module that Batocera ships (it has no qrencode)."""
    try:
        return await asyncio.get_running_loop().run_in_executor(None, _qr, url)
    except Exception:                      # noqa: BLE001  (no module, or it failed: the page shows no code)
        return None


# audio_argv and after_volume_change are in bat_display, with the sound tests
