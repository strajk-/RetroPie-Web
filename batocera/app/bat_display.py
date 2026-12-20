"""Batocera: the sound and picture group of arcade_platform.INTERFACE (audio_argv, after_volume_change, FFMPEG,
display_owned, screen_input).

Sound. PipeWire, WirePlumber and PipeWire's PulseAudio server run once for the whole machine, as root, with
XDG_RUNTIME_DIR=/var/run (S06audio). There is no per-user session as on RetroPie, so the panel's volume commands
run as root with that folder. Batocera keeps the speaker level in batocera.conf (audio.volume): S27audioconfig sets
it at boot and writes the current level back only at a clean shutdown, and WirePlumber's own state is in RAM. A
cabinet switched off at the wall would come back at the old level, so after_volume_change writes the new level at
once, as Batocera's own `batocera-audio setSystemVolume` does. Batocera keeps no mute: it starts unmuted after
every boot, whoever muted it. The panel keeps it in state/speakers ("muted" or "unmuted"): after_volume_change
writes it when the panel mutes or unmutes, and bin/retropie-web notes the changes made on the arcade itself, notes
it once more when the machine shuts down, and mutes the speakers again at the next start if they were muted.

Picture. On the PC image Xorg draws the screen (startx, with openbox and picom; ES and the games are X clients). On
the Raspberry Pi images labwc draws it (Wayland; ES and the games are its clients). Either one holds the display
device (DRM master) from the moment S31emulationstation starts it until it stops it, games included, so the
RetroPie hazard of games handing the screen over does not exist here. Before then, the boot splash's player drives
the screen directly, and whoever opens the device while nothing holds it would take it over.
  Xorg   x11grab through X (:0, with the cookie startx keeps in /var/lib/.Xauthority). Never kmsgrab: real
         Intel/AMD/NVIDIA cards keep tiled buffers that kmsgrab reads scrambled, and x11grab never opens the device.
  labwc  kmsgrab, as on RetroPie: x11grab would only see Xwayland's empty root window. The device is opened only
         while labwc runs and ES has come up under it.
This is the same choice bin/arcade-capture-run.sh (the stream) makes, ARCADE_CAPTURE=x11grab|kmsgrab from the
settings included, so the MJPEG view and the stream always read the screen the same way."""
import asyncio
import glob
import logging
import os
import re
import signal
import subprocess
import tempfile
import threading

log = logging.getLogger("arcade-control.display")

BASE = os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web")


# ---------------------------------------------------------------------------------------------- sound
RUNTIME_DIR = "/var/run"                   # PipeWire's sockets: pipewire-0 (wpctl) and pulse/native (pactl)
BATOCERA_CONF = "/userdata/system/batocera.conf"
SETTINGS_SET = "/usr/bin/batocera-settings-set"   # writes a copy and renames it, under a lock: never half a file
# `batocera-audio setSystemVolume` (the volume hotkeys, S27audioconfig at boot) notes its level here and writes it to
# audio.volume 2 s later, reading this file again at that moment
PENDING_VOLUME = "/var/run/batocera-pending-volume"
# the speakers' mute for the next start, "muted" or "unmuted"; bin/retropie-web reads and writes it too
SPEAKERS_FILE = os.path.join(os.environ.get("STATE_DIRECTORY") or os.path.join(BASE, "state"), "speakers")


def audio_argv(cmd):
    """The command run in the sound server's session: as root, like the panel itself, with PipeWire's runtime
    folder (the panel's service may have been started without it). LC_ALL=C keeps wpctl's "Volume: 0.90" and
    pactl's output in the form control.py reads."""
    return ["env", "XDG_RUNTIME_DIR=" + RUNTIME_DIR, "LC_ALL=C", *cmd]


_conf_lock = threading.Lock()
_wanted = None                             # the newest level asked for, as audio.volume's text
_mute_lock = threading.Lock()
_wanted_mute = None                        # the newest mute asked for, as SPEAKERS_FILE's text


def _keep_mute(muted):
    """Write SPEAKERS_FILE for the mute just set, whole (a new file renamed over the old one, never half a file)."""
    global _wanted_mute
    _wanted_mute = "muted" if muted else "unmuted"
    with _mute_lock:
        want = _wanted_mute
        try:
            with open(SPEAKERS_FILE, encoding="utf-8", errors="replace") as f:
                if f.read().strip() == want:
                    return
        except OSError:
            pass
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".speakers.", dir=os.path.dirname(SPEAKERS_FILE))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(want + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, SPEAKERS_FILE)
            tmp = None
        except OSError as e:
            log.warning("could not keep the speakers' mute for the next start (%s): %s", SPEAKERS_FILE, e)
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def _conf_volume():
    """audio.volume as batocera.conf has it now, or None."""
    try:
        with open(BATOCERA_CONF, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"\s*audio\.volume\s*=\s*(\S*)", line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def after_volume_change(volume, muted):
    """Keep audio.volume in batocera.conf at the level just set, as a whole percentage like Batocera writes it, and
    the mute in SPEAKERS_FILE, so the next boot starts that way even after a power cut. Runs in worker threads,
    possibly two at once: each one writes the newest level and mute, so the last write always has them."""
    global _wanted
    if muted is not None:
        _keep_mute(muted)
    if volume is None:
        return
    # the level wpctl was given (control.py sends two decimals); wpctl and audio.volume share one scale,
    # 0.90 in wpctl being 90 % in pactl and in batocera.conf
    _wanted = str(int(round(float("%.2f" % volume) * 100)))
    with _conf_lock:
        level = _wanted
        # a volume hotkey pressed just before would otherwise write its older level over this one 2 s later
        if os.path.exists(PENDING_VOLUME):
            try:
                with open(PENDING_VOLUME, "w") as f:
                    f.write(level + "\n")
            except OSError:
                pass
        if _conf_volume() == level:        # already there (set by the slider before, or by Batocera itself)
            return
        try:
            r = subprocess.run([SETTINGS_SET, "audio.volume", level], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("could not keep the volume for the next boot (audio.volume in batocera.conf): %s", e)
            return
        if r.returncode != 0:
            log.warning("could not keep the volume for the next boot: %s exited with %d: %s", SETTINGS_SET,
                        r.returncode, r.stderr.decode(errors="replace").strip())


# ---------------------------------------------------------------------------------------------- picture
REAL_FFMPEG = "/usr/bin/ffmpeg"
# The installer's link to ffmpeg under another name. Batocera's recorder ends its recordings with
# `pkill -f "ffmpeg.*x11grab"`, which would also end an ffmpeg whose command line starts with "ffmpeg".
FFMPEG = os.path.join(BASE, "bin", "arcade-grab")
X_DISPLAY = ":0"
XAUTHORITY = "/var/lib/.Xauthority"        # startx puts the X server's cookie here (S31emulationstation)
X_SOCKET = "/tmp/.X11-unix/X0"
ES_READY = "/tmp/emulationstation.ready"   # made when ES is up; only S31emulationstation stop removes it
X_NAMES = ("X", "Xorg")                    # Xorg's program name; labwc's X server is "Xwayland" and does not count
LABWC = "labwc"

_compositor = (None, None)                 # (pid, "xorg" or "labwc") of what drew the screen at the last look


def _comm(pid):
    try:
        with open("/proc/%s/comm" % pid) as f:
            return f.read().rstrip("\n")
    except OSError:
        return None


def _kind(comm):
    if comm in X_NAMES:
        return "xorg"
    if comm == LABWC:
        return "labwc"
    return None


def compositor():
    """"xorg" or "labwc", whichever draws the screen, or None while neither runs (boot splash, ES's start script
    stopped or restarting). The process found is remembered: the checks twice a second then read one small file,
    and all of /proc is searched again only after that process has ended."""
    global _compositor
    pid, kind = _compositor
    if pid is not None and _kind(_comm(pid)) == kind:
        return kind
    found = (None, None)
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        pids = []
    for d in pids:
        k = _kind(_comm(d))
        if k == "xorg":                    # Xorg first, as the stream's script does
            found = (d, k)
            break
        if k == "labwc" and found[1] is None:
            found = (d, k)
    _compositor = found
    return found[1]


def capture_mode():
    """"x11grab" or "kmsgrab" for what draws the screen now (ARCADE_CAPTURE in the settings overrides the
    choice), None while nothing does."""
    kind = compositor()
    if kind is None:
        return None
    forced = os.environ.get("ARCADE_CAPTURE", "").strip()
    if forced in ("x11grab", "kmsgrab"):
        return forced
    return "x11grab" if kind == "xorg" else "kmsgrab"


def _readable(mode):
    """True when the screen can be read with mode (capture_mode()'s answer)."""
    if mode == "x11grab":
        return os.path.exists(X_SOCKET)
    if mode == "kmsgrab":
        return os.path.exists(ES_READY)
    return False


def display_owned():
    """True while the screen can be read: X is up (x11grab), or labwc runs and ES has come up under it (kmsgrab,
    so the display device is never opened while the boot splash drives the screen)."""
    return _readable(capture_mode())


def _card_number(path):
    m = re.search(r"(\d+)$", path)
    return int(m.group(1)) if m else 0


def drm_device():
    """The display device kmsgrab reads: ARCADE_DRM_DEVICE, else the card with a screen connected, the Pi's vc4
    first (the same pick as bin/arcade-capture-run.sh)."""
    if os.environ.get("ARCADE_DRM_DEVICE"):
        return os.environ["ARCADE_DRM_DEVICE"]
    best = None
    cards = [c for c in glob.glob("/sys/class/drm/card[0-9]*") if "-" not in os.path.basename(c)]
    for card in sorted(cards, key=_card_number):
        connected = False
        for st in glob.glob(card + "-*/status"):
            try:
                with open(st) as f:
                    connected = connected or f.read().strip() == "connected"
            except OSError:
                pass
        if not connected:
            continue
        dev = "/dev/dri/" + os.path.basename(card)
        if "vc4" in os.path.realpath(card + "/device/driver"):
            return dev
        best = best or dev
    return best or "/dev/dri/card1"


async def _kms_format(device):
    """The screen buffer's pixel format for hwdownload: bgr0 for XRGB (XR24), bgra for anything else (ARGB)."""
    proc = await asyncio.create_subprocess_exec(
        FFMPEG, "-hide_banner", "-loglevel", "info", "-nostdin", "-f", "kmsgrab", "-device", device,
        "-i", "-", "-t", "0.3", "-f", "null", "-",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=6)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return "bgra"
    m = re.search(rb"Template framebuffer is \d+: \d+x\d+ format ([0-9a-f]+)", err)
    return "bgr0" if m and m.group(1) == b"34325258" else "bgra"


def _ensure_grab():
    """Put the link back if it went missing: ffmpeg started under its own name would be ended by the recorder's
    pkill. Only a fallback, the installer makes the link."""
    if os.path.exists(FFMPEG):
        return
    try:
        os.makedirs(os.path.dirname(FFMPEG), exist_ok=True)
        if os.path.islink(FFMPEG):         # a link to nowhere
            os.unlink(FFMPEG)
        os.symlink(REAL_FFMPEG, FFMPEG)
        log.warning("%s was missing: linked it to %s again", FFMPEG, REAL_FFMPEG)
    except OSError as e:
        log.warning("cannot link %s to %s: %s", FFMPEG, REAL_FFMPEG, e)


async def screen_input(fps):
    """(ffmpeg input arguments, video filter prefix, environment or None) to read the screen at fps."""
    _ensure_grab()
    # control.py waited for display_owned() already. Looking again, with the same answer deciding both the check
    # and the method, keeps the display device closed if labwc has gone since (ES's start script stopping it), and
    # never picks x11grab while nothing draws: on labwc that would read Xwayland's empty screen once it is back
    # (control.py waits for the screen again before it starts ffmpeg, so a wrong pick here would stay).
    while True:
        mode = capture_mode()
        if _readable(mode):
            break
        await asyncio.sleep(0.5)
    if mode == "kmsgrab":
        device = drm_device()
        fmt = await _kms_format(device)
        return (["-f", "kmsgrab", "-device", device, "-framerate", str(fps), "-i", "-"],
                "hwdownload,format=%s," % fmt, None)
    # x11grab (Xorg, or forced by ARCADE_CAPTURE). The environment replaces the panel's for this ffmpeg, so it is
    # the panel's own plus the X server's address and cookie.
    env = dict(os.environ, DISPLAY=X_DISPLAY, XAUTHORITY=XAUTHORITY)
    # The size is named so that _follow_size() can tell which size each grab has
    size = await _x_size(env)
    _follow_size_start()
    return (["-f", "x11grab", "-draw_mouse", "0", "-framerate", str(fps), *(["-video_size", size] if size else []),
             "-i", X_DISPLAY], "", env)


# x11grab reads the area the screen had when ffmpeg started. A smaller screen ends the read (ffmpeg fails and
# control.py starts it again at the new size), but a bigger one goes unnoticed: back from a game run in a lower
# video mode, the picture view would show only the top-left part of the screen until the viewer reconnects. The
# stream's capture script watches the size itself; for control.py's picture view (MJPEG) _follow_size() does it,
# while such a grab runs: it ends a grab whose size is no longer the screen's, and control.py starts it again.
_size_task = None
SIZE_LOOK = 2.0                            # seconds between looks at the screen's size, as the capture script does


async def _x_size(env=None):
    """The X screen's size now, "WIDTHxHEIGHT", or None when X does not answer."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "xrandr", "--current", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env or dict(os.environ, DISPLAY=X_DISPLAY, XAUTHORITY=XAUTHORITY))
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    m = re.search(rb"^Screen \d+:.* current (\d+) x (\d+)", out, re.M)
    return "%sx%s" % (m.group(1).decode(), m.group(2).decode()) if m else None


def _my_grabs():
    """[(pid, size)] of the x11grab ffmpegs this process started with a size (the picture view's)."""
    pids = set()
    for f in glob.glob("/proc/self/task/*/children"):
        try:
            with open(f) as fh:
                pids.update(fh.read().split())
        except OSError:
            pass
    grabs = []
    for pid in pids:
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as fh:
                argv = fh.read().split(b"\0")
        except OSError:
            continue
        if b"x11grab" in argv and b"-video_size" in argv[:-1]:
            grabs.append((int(pid), argv[argv.index(b"-video_size") + 1].decode(errors="replace")))
    return grabs


def _follow_size_start():
    global _size_task
    if _size_task is None or _size_task.done():
        _size_task = asyncio.ensure_future(_follow_size())


async def _follow_size():
    """Until no grab of this process runs: end each one whose size differs from the screen's."""
    try:
        while True:
            await asyncio.sleep(SIZE_LOOK)  # first: the grab screen_input was asked for is only starting
            grabs = _my_grabs()
            if not grabs:
                return
            size = await _x_size()
            if size is None:
                continue
            for pid, was in grabs:
                if was != size:
                    log.info("the screen changed from %s to %s: starting the picture view's grab again", was, size)
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass
    except Exception:
        log.exception("following the screen's size")
