"""The RetroPie side of arcade_platform (see there for what each name means): everything the panel does its own
way on RetroPie, moved here from control.py and update.py as it was. Works with Python 3.7 (RetroPie 4.8) and later.

Three RetroPie mechanisms stay in control.py, because they live on its internals: starting a game by typing into
the console (launch_game is None here), the uinput pad in EmulationStation's menus (menu_pad() gives None) and the
button-combination takeover (COMBOS_UNAVAILABLE is None), except how the game is pointed at the copies
(takeover_plan/route/unroute)."""
import asyncio
import glob
import logging
import os
import pwd
import re
import shutil
import signal
import subprocess
import xml.etree.ElementTree as ET

import library                                                     # noqa: F401  (part of the interface)
from cfgfiles import PROFILE_KEY_RE, SYSTEM_KEY_RE, SYSTEM_RE, ra_read, ra_rewrite, write_like

NAME = "retropie"
log = logging.getLogger("arcade-control")


# ---------------------------------------------------------------------------------------------- system
def _user():
    """The user that runs EmulationStation: ARCADE_USER, else the owner of RetroPie's configs, else "pi"."""
    if os.environ.get("ARCADE_USER"):
        return os.environ["ARCADE_USER"]
    try:
        return pwd.getpwuid(os.stat("/opt/retropie/configs/all").st_uid).pw_name
    except (OSError, KeyError):
        return "pi"


ARCADE_USER = _user()                      # runs EmulationStation, owns the audio session
STATE_DIR = "/var/lib/arcade-panel"        # systemd's StateDirectory= (STATE_DIRECTORY) points here
LOGIN_FILE = "/etc/arcade-panel/login"
DEVICES_FILE = "/etc/arcade-panel/devices"
SETTINGS_FILE = "/etc/default/arcade-panel"
LIBRARY_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library.py")
HINTS = {"log": "journalctl -u arcade-control", "passwd": "sudo arcade-panel-passwd USERNAME --admin"}


def home():
    return pwd.getpwnam(ARCADE_USER).pw_dir


async def ipv4_addresses():
    """The Pi's IPv4 addresses (`hostname -I`), or None if they cannot be read. IPv6 is left out: its temporary
    addresses change by themselves every day or so."""
    try:
        proc = await asyncio.create_subprocess_exec("hostname", "-I", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 5)
    except (OSError, asyncio.TimeoutError):
        return None
    return frozenset(a for a in out.decode().split() if ":" not in a)


async def restart_stream_server():
    proc = await asyncio.create_subprocess_exec("systemctl", "try-restart", "mediamtx.service",
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, err = await asyncio.wait_for(proc.communicate(), 30)
    return proc.returncode, err.decode(errors="replace").strip()


def job_running(name):
    r = subprocess.run(["systemctl", "is-active", name + ".service"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, universal_newlines=True)
    return r.stdout.strip() in ("active", "activating", "deactivating")


def start_job(name, folder, command, description, env, log, result):
    """Run `command` in a systemd service of its own (so it carries on while the panel restarts); its output goes
    to `log`, its exit code to `result`."""
    subprocess.run(["systemctl", "reset-failed", name + ".service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = subprocess.run(["systemd-run", "--unit=" + name, "--collect", "--quiet",
                        "--property=WorkingDirectory=" + folder, "--description=" + description,
                        *("--setenv=%s=%s" % kv for kv in env.items()),
                        "/bin/bash", "-c", command + ' > "$1" 2>&1; echo $? > "$2"', "update", log, result],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=30)
    if r.returncode:
        raise RuntimeError(r.stdout.strip() or "systemd-run failed")


RECOVER_CMD = ["/usr/local/sbin/arcade-panel-recover", "--previous"]


def release_problem(names, top):
    return None


def es_marker(name):
    """The marker files RetroPie's loop around EmulationStation acts on when it ends, as ES's own Quit menu
    writes them: es-restart (start ES again), es-sysrestart (reboot), es-shutdown (power off)."""
    user = pwd.getpwnam(ARCADE_USER)
    fd = os.open("/tmp/" + name, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    os.fchown(fd, user.pw_uid, user.pw_gid)
    os.close(fd)


def power_via_frontend(action, es_pid):
    es_marker("es-sysrestart" if action == "reboot" else "es-shutdown")
    os.kill(es_pid, signal.SIGTERM)
    return True


async def _systemctl(*args):
    proc = await asyncio.create_subprocess_exec("systemctl", *args, stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.PIPE)
    _, err = await asyncio.wait_for(proc.communicate(), 30)
    return proc.returncode, err.decode(errors="replace").strip()


async def power_now(action):
    return await _systemctl("--no-block", action)


async def qr_svg(url):
    if not shutil.which("qrencode"):
        return None
    proc = await asyncio.create_subprocess_exec("qrencode", "-t", "SVG", "-m", "1", "-o", "-", url,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 10)
    if proc.returncode or not out:
        return None
    return out


# ---------------------------------------------------------------------------------------------- games
def game_running():
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/comm") as f:
                    if f.read().strip() == "retroarch":
                        return True
            except OSError:
                pass
    return False


def game_info():
    """RetroPie's launcher writes system / emulator / ROM / command to /dev/shm/runcommand.info."""
    try:
        with open("/dev/shm/runcommand.info") as f:
            lines = f.read().splitlines()
        rom = os.path.splitext(os.path.basename(lines[2]))[0] if len(lines) > 2 and lines[2] else None
        return {"system": lines[0] or None, "emulator": lines[1] if len(lines) > 1 else None, "rom": rom}
    except (OSError, IndexError):
        return {"system": None, "emulator": None, "rom": None}


def panel_system(sid):
    return sid


def display_owner():
    """The program that owns the screen (its DRM master: 'retroarch', 'emulationstatio', ...), '' when nobody
    does, None when that cannot be read here. Only reads the kernel's list; never opens the display device."""
    for d in sorted(glob.glob("/sys/kernel/debug/dri/*/")):
        try:
            with open(d + "name") as f:
                if not f.read().startswith("vc4 "):
                    continue
            with open(d + "clients") as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            p = line.split()
            if len(p) > 3 and p[3] == "y" and p[0] != "ffmpeg":
                return p[0]
        return ""
    return None


def es_pid():
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    argv0 = f.read().split(b"\0")[0]
            except OSError:
                continue
            if argv0.endswith(b"/emulationstation/emulationstation"):
                return int(pid)
    return None


launch_game = None          # control.py's own launch: EmulationStation quits, the console types the game's command


def game_command(name):
    return False            # RetroArch's network command (control.py sends it) is all there is


def restart_es(pid):
    """Restart EmulationStation the way its own menu does: a marker file, then end the program; RetroPie's loop
    around it starts it again."""
    es_marker("es-restart")
    os.kill(pid, signal.SIGTERM)
    return None


def is_retroarch(emulator, core):
    return emulator.startswith("lr-")


# ---------------------------------------------------------------------------------------------- controllers
# RetroPie's own files, read and written for the cabinet controls page:
#   EmulationStation   all/emulationstation/es_input.cfg     (per controller type, used in the menus)
#   RetroArch defaults all/retroarch-joypads/<name>.cfg      (per controller type, incl. hotkeys)
#   each platform      <system>/retroarch.cfg                (input_playerN_* binds, override the defaults)
CONFIGS = os.environ.get("RETROPIE_CONFIGS", "/opt/retropie/configs")
CONFIG_ROOT = CONFIGS
ES_INPUT = os.path.join(CONFIGS, "all", "emulationstation", "es_input.cfg")
ES_INPUT_WRITE = ES_INPUT
JOYPAD_DIR = os.path.join(CONFIGS, "all", "retroarch-joypads")
ES_SYSTEMS = os.environ.get("ES_SYSTEMS", "/etc/emulationstation/es_systems.cfg")


def menu_pad():
    return None             # control.py's uinput Pad


def es_configs():
    """EmulationStation's controller configs: {deviceName: {"guid", "inputs": {name: {type, id, value}}}}."""
    out = {}
    try:
        root = ET.parse(ES_INPUT).getroot()
    except (OSError, ET.ParseError):
        return out
    for cfg in root.findall("inputConfig"):
        if cfg.get("type") != "joystick":
            continue
        inputs = {}
        for i in cfg.findall("input"):
            try:
                inputs[i.get("name")] = {"type": i.get("type"), "id": int(i.get("id")), "value": int(i.get("value"))}
            except (TypeError, ValueError):
                pass
        out[cfg.get("deviceName")] = {"guid": cfg.get("deviceGUID"), "inputs": inputs}
    return out


def render_es_input(es_ch):
    """es_input.cfg with the changes, written the way EmulationStation (pugixml) writes it."""
    root = ET.parse(ES_INPUT).getroot()
    for cfg in root.findall("inputConfig"):
        inputs = es_ch.get(cfg.get("deviceName"))
        if cfg.get("type") != "joystick" or inputs is None:
            continue
        for fn, inp in inputs.items():
            existing = [i for i in cfg.findall("input") if i.get("name") == fn]
            for extra in existing[1:] if inp is not None else existing:
                cfg.remove(extra)
            if inp is None:
                continue
            attrs = {"name": fn, "type": inp["type"], "id": str(inp["id"]), "value": str(inp["value"])}
            if existing:                     # change it where it is, so the file changes as little as possible
                existing[0].attrib.clear()
                existing[0].attrib.update(attrs)
            else:
                ET.SubElement(cfg, "input", attrs)
    getattr(ET, "indent", _indent)(root, space="  ")
    return ('<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode").replace(" />", "/>") + "\n").encode()


def _indent(elem, space="  ", level=0):
    """ET.indent for Pythons before 3.9 (RetroPie 4.8 has 3.7), with the same result: every element on its own line,
    indented by depth. Without it, saving EmulationStation's controls failed there."""
    pad = "\n" + level * space
    if len(elem):
        if not (elem.text or "").strip():
            elem.text = pad + space
        for child in elem:
            _indent(child, space, level + 1)
        if not (child.tail or "").strip():
            child.tail = pad
    if level and not (elem.tail or "").strip():
        elem.tail = pad


def profiles():
    """RetroArch controller profiles by device name: {name: {"file": path, "binds": {...}}}."""
    out = {}
    try:
        names = sorted(os.listdir(JOYPAD_DIR))
    except OSError:
        names = []
    for fn in names:
        if fn.endswith(".cfg"):
            path = os.path.join(JOYPAD_DIR, fn)
            values = ra_read(path)
            if values.get("input_device"):
                out[values["input_device"]] = {"file": fn, "binds": {k: v for k, v in values.items() if PROFILE_KEY_RE.match(k)}}
    return out


def render_profiles(prof_ch, profs):
    return ra_rewrite({os.path.join(JOYPAD_DIR, profs[name]["file"]): binds for name, binds in prof_ch.items()})


def systems():
    """Platforms with their own RetroArch config, with ROM counts and player binds."""
    names, exts = {}, {}
    try:
        for s in ET.parse(ES_SYSTEMS).getroot().findall("system"):
            if s.findtext("name"):
                names[s.findtext("name")] = s.findtext("fullname") or s.findtext("name")
                exts[s.findtext("name")] = tuple((s.findtext("extension") or "").split())
    except (OSError, ET.ParseError):
        pass
    roms_dir = os.path.join(pwd.getpwnam(ARCADE_USER).pw_dir, "RetroPie", "roms")
    out = []
    for sid in sorted(os.listdir(CONFIGS)):
        cfg = os.path.join(CONFIGS, sid, "retroarch.cfg")
        if sid == "all" or not SYSTEM_RE.match(sid) or not os.path.isfile(cfg):
            continue
        try:                              # games only, as EmulationStation counts them: not saves or .sbi files
            roms = sum(1 for e_ in os.scandir(os.path.join(roms_dir, sid))
                       if not e_.name.startswith(".") and (not exts.get(sid) or e_.name.endswith(exts[sid])))
        except OSError:
            roms = 0
        values = ra_read(cfg)
        binds = {k: v for k, v in values.items() if SYSTEM_KEY_RE.match(k)}
        ports = {k: v for k, v in values.items() if re.match(r"input_player[1-4]_joypad_index$", k)}
        out.append({"id": sid, "name": names.get(sid, sid), "roms": roms, "binds": binds, "ports": ports})
    return out


def system_cfg(sid):
    return os.path.join(CONFIGS, sid, "retroarch.cfg")


def joypad_driver():
    """RetroArch's joypad driver as RetroPie's main config sets it ("udev" when unset: RetroPie's default)."""
    return ra_read(os.path.join(CONFIGS, "all", "retroarch.cfg")).get("input_joypad_driver") or "udev"


def joystick_order(found):
    """RetroArch's player order: udev lists the joysticks sorted by their sysfs path."""
    return sorted(found, key=lambda d: d["syspath"])


def is_virtual(syspath, phys):
    return "/virtual/" in syspath


COMBOS_UNAVAILABLE = None
# EmulationStation reads es_input.cfg when it starts: the page offers its restart button after a save
reload_es_input = None


def reload_restarts_es():
    return True


def render_systems(sys_ch):
    """{path: new content} of the platforms' retroarch.cfg files that the binds change."""
    return ra_rewrite({system_cfg(sid): binds for sid, binds in sys_ch.items()})
# the Games page keeps its own sentence about starting a game (EmulationStation closes, then starts again)
LAUNCH_NOTE = None


# and every page its own texts: they are written for RetroPie
def page_texts():
    return None


# RetroPie's launcher runs these scripts (as the RetroPie user, with the platform as $1) just before the emulator
# starts and after it ends: the copies must be in place before RetroArch looks for controllers. One line each,
# added next to whatever the scripts already hold; uninstalling the panel removes the lines with this mark.
HOOK_MARK = "# arcade-panel: button combinations"
HOOKS = {"runcommand-onstart.sh": "start", "runcommand-onend.sh": "end"}


def ensure_game_hooks():
    for name, what in HOOKS.items():
        path = os.path.join(CONFIGS, "all", name)
        line = f'curl -s -m 3 -o /dev/null "http://127.0.0.1:8890/internal/game-{what}?system=$1&emulator=$2" 2>/dev/null  {HOOK_MARK}\n'
        try:
            with open(path) as f:
                text = f.read()
        except FileNotFoundError:
            text = None
        if text is not None and HOOK_MARK in text:
            continue
        if text is None:
            with open(path, "w") as f:
                f.write("#!/bin/bash\n" + line)
            user = pwd.getpwnam(ARCADE_USER)
            os.chown(path, user.pw_uid, user.pw_gid)
            os.chmod(path, 0o755)
        else:                                 # first thing after the #! line: the script's own code may exit early
            lines = text.splitlines(keepends=True)
            at = 1 if lines and lines[0].startswith("#!") else 0
            if at and not lines[0].endswith("\n"):
                lines[0] += "\n"
            lines[at:at] = [line]
            write_like(path, "".join(lines).encode())
        log.info("added the launch hook for button combinations to %s", path)


# A game with button combinations (control.py's Takeover made a copy of every encoder): only root may open the real
# encoders for this game (their group and other permissions come off, which also masks logind's ACL), so RetroArch,
# which runs as the RetroPie user and takes the lowest free slot in sysfs order, finds the copies in their places.
def takeover_plan(opened):
    """What takeover_route changes, noted before it does: the encoders' real permissions."""
    return {"hidden": [{"path": o["info"]["path"], "mode": os.stat(o["info"]["path"]).st_mode & 0o7777} for o in opened]}


def takeover_route(state, opened):
    for o, h in zip(opened, state["hidden"]):
        os.chmod(h["path"], h["mode"] & ~0o066)
        o["dev"].grab()


def takeover_unroute(state):
    """Every encoder hidden for a combination game gets its permissions back (also after a crash)."""
    for h in (state or {}).get("hidden", []):
        try:
            os.chmod(h["path"], h["mode"])
        except (OSError, KeyError, TypeError):
            pass


# ---------------------------------------------------------------------------------------------- sound and picture
def audio_argv(cmd):
    """The command run in the RetroPie user's session (its sound server)."""
    uid = pwd.getpwnam(ARCADE_USER).pw_uid
    return ["runuser", "-u", ARCADE_USER, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{uid}", "LC_ALL=C", *cmd]


def after_volume_change(volume, muted):
    pass


FFMPEG = "/usr/bin/ffmpeg"
def find_display():
    """(device, debugfs dir) of the display to capture: ARCADE_DRM_DEVICE, else the card that has a screen
    connected, the Pi's own vc4 first (card1 on a Pi 4 with the KMS driver, card0 with the older fake-KMS one)."""
    best = None
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        if "-" in os.path.basename(card):
            continue
        connected = False
        for st in glob.glob(card + "-*/status"):
            try:
                with open(st) as f:
                    connected = connected or f.read().strip() == "connected"
            except OSError:
                pass
        vc4 = "vc4" in os.path.realpath(card + "/device/driver")
        score = (connected, vc4)
        if best is None or score > best[0]:
            best = (score, card)
    device = os.environ.get("ARCADE_DRM_DEVICE") or ("/dev/dri/" + os.path.basename(best[1]) if best else "/dev/dri/card1")
    dev_name = os.path.basename(os.path.realpath(f"/sys/class/drm/{os.path.basename(device)}/device"))
    debug = None
    for d in sorted(glob.glob("/sys/kernel/debug/dri/*/")):
        try:
            with open(d + "name") as f:
                name = f.read()
        except OSError:
            continue
        if f"dev={dev_name} " in name + " " or (debug is None and name.startswith("vc4 ")):
            debug = d
            if f"dev={dev_name} " in name + " ":
                break
    return device, debug


DRM_DEVICE, DRI_DEBUG = find_display()


def _dri_clients_file():
    return DRI_DEBUG + "clients" if DRI_DEBUG else None


def display_owned():
    """True while EmulationStation or a game owns the screen (DRM master). Opening the display device
    while nobody owns it would make us the owner and stop the next game / ES from starting."""
    path = _dri_clients_file()
    if not path:
        return False
    try:
        with open(path) as f:
            for line in f.readlines()[1:]:
                cols = line.split()
                if len(cols) > 3 and cols[3] == "y" and cols[0] != "ffmpeg":
                    return True
    except OSError:
        pass
    return False


async def probe_screen_format():
    """Pixel format of the screen buffer: EmulationStation uses ARGB, games use XRGB."""
    proc = await asyncio.create_subprocess_exec(
        FFMPEG, "-hide_banner", "-loglevel", "info", "-nostdin", "-f", "kmsgrab", "-device", DRM_DEVICE,
        "-i", "-", "-t", "0.3", "-f", "null", "-",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=6)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return "bgra"
    m = re.search(rb"Template framebuffer is \d+: \d+x\d+ format ([0-9a-f]+)", err)
    return "bgr0" if m and m.group(1) == b"34325258" else "bgra"


async def screen_input(fps):
    """ffmpeg's input for the screen: kmsgrab, downloaded in the screen buffer's pixel format."""
    fmt = await probe_screen_format()
    return ["-f", "kmsgrab", "-device", DRM_DEVICE, "-framerate", str(fps), "-i", "-"], f"hwdownload,format={fmt},", None


# ---------------------------------------------------------------------------------------------- the web pad in games
def game_input():
    return None             # players 1 and 2: RetroArch's network pads; the extra player: control.py's Pad
