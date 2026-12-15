#!/usr/bin/env python3
"""Arcade web gamepad: receives button/axis events over a WebSocket and injects them as a
virtual pad that copies the real arcade pad's identity (name and ids), so EmulationStation and
RetroArch already know its mapping. Listens on localhost only; Caddy provides the login in front of it.

The virtual pad exists only while at least one browser is connected (plus a short grace
period), so it never shows up as a permanent extra controller.

Machine settings come from /etc/default/arcade-panel (see arcade-panel.example next to it); the
defaults suit a Raspberry Pi 4 running RetroPie with a "Zero Delay" DragonRise USB encoder."""
import asyncio
import base64
import glob
import hashlib
import hmac
import io
import json
import logging
import os
import pwd
import re
import secrets
import shutil
import signal
import socket
import struct
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlparse

import bcrypt
from aiohttp import web, WSMsgType
from evdev import AbsInfo, InputDevice, UInput, ecodes as e, list_devices

ARCADE_USER = os.environ.get("ARCADE_USER", "pi")      # runs EmulationStation, owns the audio session
NAME = os.environ.get("PAD_NAME", "DragonRise Inc.   Generic   USB  Joystick  ")
PAD_IDS = {key: int(os.environ.get("PAD_" + key.upper(), default), 0)
           for key, default in (("vendor", "0x0079"), ("product", "0x0006"), ("version", "0x0110"))}


def _buttons():
    """RetroPad button -> the evdev button it is on the real pad (override: PAD_BUTTONS="a=BTN_THUMB ...")."""
    buttons = {
        "x": e.BTN_TRIGGER, "a": e.BTN_THUMB, "y": e.BTN_THUMB2, "b": e.BTN_TOP,
        "l": e.BTN_TOP2, "r": e.BTN_PINKIE, "select": e.BTN_BASE, "start": e.BTN_BASE2,
    }
    for item in os.environ.get("PAD_BUTTONS", "").split():
        name, _, code = item.partition("=")
        if name not in buttons or not isinstance(getattr(e, code, None), int):
            raise SystemExit(f"PAD_BUTTONS: cannot use {item!r} (expected e.g. a=BTN_THUMB)")
        buttons[name] = getattr(e, code)
    return buttons


BUTTONS = _buttons()
AXES = {"x": e.ABS_X, "y": e.ABS_Y}
DIRECTIONS = {"left": ("x", -1), "right": ("x", 1), "up": ("y", -1), "down": ("y", 1)}
AXIS_VALUE = {-1: 0, 0: 127, 1: 255}
GRACE_SECONDS = 10

log = logging.getLogger("arcade-control")


class Pad:
    def __init__(self):
        self.ui = None
        self.clients = 0
        self.timer = None
        self.down = set()
        self.axes = {"x": 0, "y": 0}
        self.busy = False

    def _create(self):
        cap = {
            e.EV_KEY: list(BUTTONS.values()),
            e.EV_ABS: [(e.ABS_X, AbsInfo(127, 0, 255, 0, 15, 0)),
                       (e.ABS_Y, AbsInfo(127, 0, 255, 0, 15, 0))],
        }
        self.ui = UInput(cap, name=NAME, bustype=0x03, **PAD_IDS)
        log.info("virtual pad created")

    def _destroy(self):
        self.release_all()
        if self.ui:
            self.ui.close()
            self.ui = None
            log.info("virtual pad removed")

    def connect(self):
        self.clients += 1
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if not self.ui:
            self._create()

    def disconnect(self):
        self.clients = max(0, self.clients - 1)
        if self.clients == 0:
            self.release_all()
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(GRACE_SECONDS, self._destroy)

    def release_all(self):
        if not self.ui:
            return
        for name in list(self.down):
            self.ui.write(e.EV_KEY, BUTTONS[name], 0)
        self.down.clear()
        for name, code in AXES.items():
            self.ui.write(e.EV_ABS, code, AXIS_VALUE[0])
            self.axes[name] = 0
        self.ui.syn()

    def button(self, name, state):
        if not self.ui or name not in BUTTONS:
            return
        if state:
            self.down.add(name)
        else:
            self.down.discard(name)
        self.ui.write(e.EV_KEY, BUTTONS[name], 1 if state else 0)
        self.ui.syn()

    def axis(self, name, value):
        if not self.ui or name not in AXES or value not in AXIS_VALUE:
            return
        self.axes[name] = value
        self.ui.write(e.EV_ABS, AXES[name], AXIS_VALUE[value])
        self.ui.syn()

    async def combo(self, parts):
        """Press several buttons together (RetroArch hotkeys such as select+start), then release.
        Parts are button names or d-pad directions; the first one (the hotkey button) goes down first."""
        if not self.ui or self.busy or not (1 <= len(parts) <= 3):
            return
        if any(p not in BUTTONS and p not in DIRECTIONS for p in parts):
            return
        self.busy = True
        try:
            for p in parts:
                self._set(p, True)
                await asyncio.sleep(0.06)
            await asyncio.sleep(0.25)
            for p in reversed(parts):
                self._set(p, False)
                await asyncio.sleep(0.04)
        finally:
            self.busy = False

    def _set(self, part, down):
        if part in BUTTONS:
            self.button(part, down)
        else:
            axis, value = DIRECTIONS[part]
            self.axis(axis, value if down else 0)


pad = Pad()


# ----------------------------------------------------------------------------------------------
# In games: RetroArch puts the web pad on the next free player (P3), which 2-player games ignore,
# and it only takes gamepad hotkeys from player 1's controller. So while a game runs we feed
# RetroArch directly: Network RetroPad (UDP 55400 + player-1) for the chosen player, and network
# commands (UDP 55355) for quit/save/load. Both ports are firewalled to the Pi (arcade-firewall).
# Packet format from RetroArch 1.19.1 input_driver.h: struct remote_message {int port, device,
# index, id; uint16_t state;} = 20 bytes on this 32-bit ARM build.
RETROPAD = {"b": 0, "y": 1, "select": 2, "start": 3, "a": 8, "x": 9, "l": 10, "r": 11}
RETROPAD_DIR = {"x": {-1: 6, 1: 7}, "y": {-1: 4, 1: 5}}      # left/right, up/down
RA_COMMANDS = {"QUIT", "SAVE_STATE", "LOAD_STATE", "STATE_SLOT_PLUS", "STATE_SLOT_MINUS",
               "MENU_TOGGLE", "RESET", "PAUSE_TOGGLE"}
RA_CMD_PORT, RA_REMOTE_BASE, DEVICE_JOYPAD = 55355, 55400, 1


class RetroArch:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.running = False
        self.player = 1                  # 1 or 2 = drive that player in games; 0 = extra pad (old behaviour)
        self.held = {1: set(), 2: set()}

    @staticmethod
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

    def _send(self, player, rid, down):
        pkt = struct.pack("<iiiiHxx", player - 1, DEVICE_JOYPAD, 0, rid, 1 if down else 0)
        try:
            self.sock.sendto(pkt, ("127.0.0.1", RA_REMOTE_BASE + player - 1))
        except OSError:
            pass
        (self.held[player].add if down else self.held[player].discard)(rid)

    def drives(self, player):
        """True if presses for this player go to RetroArch (a game runs and it is player 1 or 2)."""
        return self.running and player in (1, 2)

    def button(self, name, down, player):
        if name not in RETROPAD:
            return
        rid = RETROPAD[name]
        if down:
            self._send(player, rid, True)
        else:                             # release on that player, or on every player it may be held on
            for p in ((player,) if player in (1, 2) else (1, 2)):
                if rid in self.held[p]:
                    self._send(p, rid, False)

    def axis(self, name, value, player):
        if name not in RETROPAD_DIR:
            return
        for p in ((player,) if player in (1, 2) else (1, 2)):
            for rid in RETROPAD_DIR[name].values():
                if rid in self.held[p]:
                    self._send(p, rid, False)
        if value in (-1, 1) and player in (1, 2):
            self._send(player, RETROPAD_DIR[name][value], True)

    def release_all(self):
        for p in (1, 2):
            for rid in list(self.held[p]):
                self._send(p, rid, False)

    def command(self, name):
        if name in RA_COMMANDS and self.running:
            try:
                self.sock.sendto((name + "\n").encode(), ("127.0.0.1", RA_CMD_PORT))
                log.info("retroarch command %s", name)
            except OSError:
                pass


ra = RetroArch()
clients = set()


game_info = {"system": None, "emulator": None, "rom": None}


def read_game_info():
    """RetroPie's launcher writes system / emulator / ROM / command to /dev/shm/runcommand.info."""
    try:
        with open("/dev/shm/runcommand.info") as f:
            lines = f.read().splitlines()
        rom = os.path.splitext(os.path.basename(lines[2]))[0] if len(lines) > 2 and lines[2] else None
        return {"system": lines[0] or None, "emulator": lines[1] if len(lines) > 1 else None, "rom": rom}
    except (OSError, IndexError):
        return {"system": None, "emulator": None, "rom": None}


def state_msg():
    return json.dumps({"t": "state", "game": ra.running, "player": ra.player, **game_info})


async def broadcast_state():
    msg = state_msg()
    for ws in list(clients):
        try:
            await ws.send_str(msg)
        except (ConnectionResetError, RuntimeError):
            pass


async def watch_game(app):
    """Notice games starting/ending; release everything held so nothing gets stuck across the switch."""
    async def loop():
        while True:
            running = await asyncio.get_running_loop().run_in_executor(None, RetroArch.game_running)
            if running != ra.running:
                if running:
                    await listener.stop()         # give the encoders back to RetroArch at once
                ra.release_all()
                pad.release_all()
                ra.running = running
                game_info.update(read_game_info() if running else {"system": None, "emulator": None, "rom": None})
                log.info("game %s %s", "started" if running else "ended",
                         f"({game_info['system']}, {game_info['emulator']}: {game_info['rom']})" if running else "")
                await broadcast_state()
            await asyncio.sleep(1)
    app["game_watch"] = asyncio.ensure_future(loop())


# player: 1 or 2 = that player in games, 0 = the extra pad. Each browser device can pick its own player;
# messages without one follow the panel's player choice (ra.player).
def route_button(name, down, player):
    if down:
        if ra.drives(player):
            ra.button(name, True, player)
        else:
            pad.button(name, True)
    else:                                 # releases go to both paths, so nothing stays pressed
        pad.button(name, False)
        ra.button(name, False, player)


def route_axis(name, value, player):
    if value != 0:
        if ra.drives(player):
            pad.axis(name, 0)
            ra.axis(name, value, player)
        else:
            ra.axis(name, 0, player)
            pad.axis(name, value)
    else:
        pad.axis(name, 0)
        ra.axis(name, 0, player)


def same_origin(request):
    """Block cross-site requests: a browser sends the session cookie along with them."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    return urlparse(origin).netloc == request.host


# ----------------------------------------------------------------------------------------------
# Login. The panel has its own sign-in page (www/login.html). Caddy asks /auth/check before every
# request (forward_auth): a valid session cookie lets the request through, anything else is sent to
# /login. Accounts live in LOGIN_FILE, one "username bcrypt-hash" per line, written by
# arcade-panel-passwd. A session is a signed cookie; changing a password signs that user out everywhere.
LOGIN_FILE = os.environ.get("ARCADE_LOGIN_FILE", "/etc/arcade-panel/login")
STATE_DIR = os.environ.get("STATE_DIRECTORY", "/var/lib/arcade-panel")    # set by systemd StateDirectory=
COOKIE = "arcade_session"
REMEMBER_SECONDS = 30 * 24 * 3600         # "keep me signed in"
SESSION_SECONDS = 12 * 3600               # otherwise: until the browser closes, at most 12 hours
USER_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
FAIL_LIMIT, FAIL_WINDOW, LOCK_SECONDS = 5, 600, 60     # 5 wrong passwords in 10 min -> wait a minute
_users = {"mtime": None, "users": {}}
_failures = {}
_secret = None
_dummy_hash = None


def load_users():
    """{username: bcrypt hash}; re-read whenever the file changes."""
    try:
        mtime = os.stat(LOGIN_FILE).st_mtime_ns
    except OSError:
        return {}
    if mtime != _users["mtime"]:
        users = {}
        with open(LOGIN_FILE) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and USER_RE.fullmatch(parts[0]):
                    users[parts[0]] = parts[1]
        _users.update(mtime=mtime, users=users)
    return _users["users"]


def session_secret():
    global _secret
    if _secret is None:
        path = os.path.join(STATE_DIR, "session-key")
        try:
            with open(path, "rb") as f:
                _secret = f.read()
        except FileNotFoundError:
            _secret = secrets.token_bytes(32)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(_secret)
    return _secret


def _sign(user, hashed, body):
    key = hmac.new(session_secret(), f"{user}\0{hashed}".encode(), hashlib.sha256).digest()
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def make_session(user, hashed, seconds):
    body = f"{user}:{int(time.time()) + seconds}"
    return f"{body}:{_sign(user, hashed, body)}"


def session_user(request):
    """The signed-in user for this request, or None."""
    try:
        user, expires, sig = request.cookies.get(COOKIE, "").rsplit(":", 2)
        expires = int(expires)
    except ValueError:
        return None
    hashed = load_users().get(user)
    if not hashed or expires < time.time():
        return None
    return user if hmac.compare_digest(_sign(user, hashed, f"{user}:{expires}"), sig) else None


def check_password(password, hashed):
    """bcrypt check; unknown users are checked against a dummy hash so both take the same time."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt(12))
    h = (hashed or "").encode()
    if h and not h.startswith(b"$2"):     # Caddy's older base64-wrapped form
        try:
            h = base64.b64decode(h)
        except ValueError:
            h = b""
    try:
        ok = bcrypt.checkpw(password.encode()[:72], h or _dummy_hash)
    except ValueError:
        ok = False
    return ok and bool(hashed)


def client_ip(request):
    return request.headers.get("X-Forwarded-For", request.remote or "?").split(",")[-1].strip()


async def auth_check(request):
    """Caddy's forward_auth asks this before every request: 2xx lets it through, anything else is
    returned to the browser. Pages go to the login page; everything else just gets 401."""
    if session_user(request):
        return web.Response(status=200)
    uri = request.headers.get("X-Forwarded-Uri", "/")
    method = request.headers.get("X-Forwarded-Method", "GET")
    if method == "GET" and not uri.startswith(("/api/", "/ws", "/video/", "/hls/")):
        nxt = "" if uri in ("/", "") else "?next=" + quote(uri, safe="")
        return web.Response(status=302, headers={"Location": "/login" + nxt, "Cache-Control": "no-store"})
    return web.Response(status=401, text="sign in first")


async def auth_status(request):
    user = session_user(request)
    if not user:
        return web.json_response({"user": None}, status=401)
    return web.json_response({"user": user})


async def auth_login(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    ip = client_ip(request)
    now = time.monotonic()
    recent = [t for t in _failures.get(ip, []) if now - t < FAIL_WINDOW]
    if len(recent) >= FAIL_LIMIT and now - recent[-1] < LOCK_SECONDS:
        wait = int(LOCK_SECONDS - (now - recent[-1])) + 1
        return web.json_response({"error": f"Too many wrong passwords. Try again in {wait} s."}, status=429)
    try:
        data = await request.json()
        user, password = str(data["user"]).strip(), str(data["password"])
        remember = data.get("remember") is True
    except (ValueError, KeyError, TypeError, AttributeError):
        return web.json_response({"error": "Fill in your username and password."}, status=400)
    hashed = load_users().get(user) if USER_RE.fullmatch(user) and len(password) <= 1024 else None
    ok = await asyncio.get_running_loop().run_in_executor(None, check_password, password, hashed)
    if not ok:
        recent.append(now)
        _failures[ip] = recent[-FAIL_LIMIT:]
        log.warning("failed login for %r from %s", user[:32], ip)
        await asyncio.sleep(1)
        return web.json_response({"error": "Wrong username or password."}, status=401)
    _failures.pop(ip, None)
    seconds = REMEMBER_SECONDS if remember else SESSION_SECONDS
    resp = web.json_response({"user": user})
    resp.set_cookie(COOKIE, make_session(user, hashed, seconds), max_age=seconds if remember else None,
                    path="/", httponly=True, samesite="Lax",
                    secure=request.headers.get("X-Forwarded-Proto") == "https")
    log.info("%s signed in from %s", user, ip)
    return resp


async def auth_logout(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    resp = web.json_response({"user": None})
    resp.del_cookie(COOKIE, path="/")
    return resp


@web.middleware
async def require_session(request, handler):
    """The same check for this service's own endpoints, in case anything reaches it around Caddy."""
    if request.path.startswith(("/api/", "/ws")) and not session_user(request):
        return web.Response(status=401, text="sign in first")
    return await handler(request)


async def ws_handler(request):
    if not same_origin(request):
        return web.Response(status=403, text="bad origin")
    ws = web.WebSocketResponse(heartbeat=15, max_msg_size=4096)
    await ws.prepare(request)
    pad.connect()
    clients.add(ws)
    await ws.send_str(state_msg())
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
                kind = data.get("t")
                player = data.get("p")
                player = player if player in (0, 1, 2) and not isinstance(player, bool) else ra.player
                if kind == "btn":
                    route_button(str(data.get("b")), int(data.get("d")) == 1, player)
                elif kind == "axis":
                    route_axis(str(data.get("a")), int(data.get("v")), player)
                elif kind == "cmd":
                    ra.command(str(data.get("c")))
                elif kind == "player":
                    p = int(data.get("p"))
                    if p in (0, 1, 2) and p != ra.player:
                        ra.release_all()
                        pad.release_all()
                        ra.player = p
                        log.info("web pad now drives %s", f"player {p}" if p else "an extra player")
                        await broadcast_state()
            except (ValueError, TypeError, AttributeError):
                continue
    finally:
        clients.discard(ws)
        if not clients:
            ra.release_all()
        pad.disconnect()
    return ws


async def status(request):
    return web.json_response({"clients": pad.clients, "pad": pad.ui is not None,
                              "game": ra.running, "player": ra.player, **game_info})


async def wpctl(*args):
    """Run wpctl against the desktop user's PipeWire session and return (rc, stdout)."""
    proc = await asyncio.create_subprocess_exec(
        "runuser", "-u", ARCADE_USER, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{pwd.getpwnam(ARCADE_USER).pw_uid}",
        "wpctl", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
    return proc.returncode, out.decode().strip()


async def audio_state():
    rc, out = await wpctl("get-volume", "@DEFAULT_AUDIO_SINK@")   # "Volume: 1.00 [MUTED]"
    if rc != 0:
        return None
    parts = out.split()
    try:
        volume = float(parts[1])
    except (IndexError, ValueError):
        volume = None
    return {"muted": "[MUTED]" in out, "volume": volume}


async def client_log(request):
    """Browser-side diagnostics for the live view (WebRTC states), written to the journal."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    try:
        data = await request.json()
        text = json.dumps(data, separators=(",", ":"))[:1500]
    except (ValueError, TypeError):
        return web.Response(status=400)
    ua = request.headers.get("User-Agent", "")[:120]
    log.info("clientlog %s | %s", text, ua)
    return web.Response(status=204)


FFMPEG = "/usr/bin/ffmpeg"
DRM_DEVICE = os.environ.get("ARCADE_DRM_DEVICE") or "/dev/dri/card1"   # vc4 display on a Pi 4 (KMS driver)
MAX_MJPEG_VIEWERS = 2
mjpeg_viewers = 0


def _dri_clients_file():
    for d in glob.glob("/sys/kernel/debug/dri/*/"):
        try:
            with open(d + "name") as f:
                if f.read().startswith("vc4 "):
                    return d + "clients"
        except OSError:
            pass
    return None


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


async def wait_for_owner():
    while True:
        while not display_owned():
            await asyncio.sleep(0.5)
        await asyncio.sleep(1.5)                 # let a starting game settle
        if display_owned():
            return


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


async def mjpeg(request):
    """Smooth, low-delay fallback video for browsers that cannot do WebRTC: motion JPEG, no audio.
    A software ffmpeg runs only while someone is watching."""
    global mjpeg_viewers
    if mjpeg_viewers >= MAX_MJPEG_VIEWERS:
        return web.Response(status=503, text="too many viewers")
    mjpeg_viewers += 1
    resp = web.StreamResponse(headers={
        "Content-Type": "multipart/x-mixed-replace;boundary=ffmpeg", "Cache-Control": "no-store"})
    await resp.prepare(request)
    proc = None
    try:
        while True:
            await wait_for_owner()
            fmt = await probe_screen_format()
            await wait_for_owner()
            proc = await asyncio.create_subprocess_exec(
                FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-f", "kmsgrab", "-device", DRM_DEVICE, "-framerate", "30", "-i", "-",
                "-vf", f"hwdownload,format={fmt},scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuvj420p",
                "-c:v", "mjpeg", "-q:v", "5", "-f", "mpjpeg", "-",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                await resp.write(chunk)
            await proc.wait()          # ffmpeg stopped (screen format changed, e.g. a game started): restart
            proc = None
            await asyncio.sleep(0.3)
    except ConnectionResetError:
        pass
    finally:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        mjpeg_viewers -= 1
    return resp


async def audio_get(request):
    state = await audio_state()
    if state is None:
        return web.json_response({"error": "audio server not reachable"}, status=503)
    return web.json_response(state)


async def audio_mute(request):
    # Changing state must come from our own page, not another site using the cached login.
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    try:
        data = await request.json()
        muted = data.get("muted")
        volume = data.get("volume")
        if muted is not None and not isinstance(muted, bool):
            raise ValueError
        if volume is not None:
            if isinstance(volume, bool) or not isinstance(volume, (int, float)):
                raise ValueError
            volume = min(1.0, max(0.0, float(volume)))     # never above 100 %
        if muted is None and volume is None:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return web.Response(status=400, text="expected {\"muted\": true|false} and/or {\"volume\": 0..1}")
    rc = 0
    if volume is not None:
        rc, _ = await wpctl("set-volume", "@DEFAULT_AUDIO_SINK@", f"{volume:.2f}")
    if muted is not None and rc == 0:
        rc, _ = await wpctl("set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0")
    state = await audio_state()
    if rc != 0 or state is None:
        return web.json_response({"error": "could not change the speakers"}, status=503)
    log.info("speakers %s, volume %s", "muted" if state["muted"] else "on", state["volume"])
    return web.json_response(state)


# ----------------------------------------------------------------------------------------------
# Cabinet controls (setup.html). The user draws the cabinet's control panel, teaches the panel which
# encoder input each drawn control is (by pressing it), and assigns functions. The mappings stay in
# RetroPie's own files, read and written here; the panel keeps no copy of them:
#   EmulationStation   all/emulationstation/es_input.cfg     (per controller type, used in the menus)
#   RetroArch defaults all/retroarch-joypads/<name>.cfg      (per controller type, incl. hotkeys)
#   each platform      <system>/retroarch.cfg                (input_playerN_* binds, override the defaults)
# Only the drawing and the "which input is this control" data are the panel's own (cabinet.json).
CONFIGS = os.environ.get("RETROPIE_CONFIGS", "/opt/retropie/configs")
ES_INPUT = os.path.join(CONFIGS, "all", "emulationstation", "es_input.cfg")
JOYPAD_DIR = os.path.join(CONFIGS, "all", "retroarch-joypads")
ES_SYSTEMS = os.environ.get("ES_SYSTEMS", "/etc/emulationstation/es_systems.cfg")
CABINET_FILE = os.path.join(STATE_DIR, "cabinet.json")
BACKUP_DIR = os.path.join(STATE_DIR, "backups")
KEEP_BACKUPS = 20
LISTEN_IDLE = float(os.environ.get("ARCADE_LISTEN_IDLE", "120"))   # stop grabbing the cabinet after this long without a press
RA_FUNCS = ("up", "down", "left", "right", "a", "b", "x", "y", "l", "r", "l2", "r2", "l3", "r3", "select", "start")
HOTKEYS = ("enable_hotkey", "exit_emulator", "menu_toggle", "save_state", "load_state", "reset",
           "state_slot_increase", "state_slot_decrease", "pause_toggle", "hold_fast_forward")
ES_FUNCS = ("up", "down", "left", "right", "a", "b", "x", "y", "start", "select", "pageup", "pagedown")
SYSTEM_KEY_RE = re.compile(r"input_player[1-4]_(%s)_(btn|axis)$" % "|".join(RA_FUNCS))
PROFILE_KEY_RE = re.compile(r"input_(%s)_(btn|axis)$" % "|".join(RA_FUNCS + HOTKEYS))
BIND_RE = re.compile(r"(nul|\d{1,2}|[+-]\d{1,2}|h\d(up|down|left|right))$")
SYSTEM_RE = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,31}$")
ES_HAT = {"up": 1, "right": 2, "down": 4, "left": 8}
BACKUP_RE = re.compile(r"(\d{8}-\d{6})(?:-(\d+))?$")


def _backup_order(name):
    m = BACKUP_RE.match(name)
    return (m.group(1), int(m.group(2) or 1))


def ra_read(path):
    """key -> value of a RetroArch config file (lines like  key = "value")."""
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r'\s*([A-Za-z0-9_]+)\s*=\s*"?([^"\n]*)"?\s*$', line)
                if m:
                    values[m.group(1)] = m.group(2)
    except OSError:
        pass
    return values


def ra_update(text, changes):
    """Set keys in a RetroArch config's text: replace the line where the key is, else add it before a
    trailing #include (RetroPie keeps that last) or at the end."""
    lines = text.splitlines(keepends=True)
    found = set()
    for i, line in enumerate(lines):          # every occurrence: RetroArch uses the last one
        m = re.match(r"\s*([A-Za-z0-9_]+)\s*=", line)
        if m and m.group(1) in changes:
            lines[i] = f'{m.group(1)} = "{changes[m.group(1)]}"\n'
            found.add(m.group(1))
    todo = {k: v for k, v in changes.items() if k not in found}
    if todo:
        new = [f'{k} = "{v}"\n' for k, v in todo.items()]
        at = len(lines)
        while at > 0 and (not lines[at - 1].strip() or lines[at - 1].lstrip().startswith("#include")):
            at -= 1
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines[at:at] = new
    return "".join(lines)


def write_like(path, data):
    """Replace a file atomically, keeping its owner and mode."""
    st = os.stat(path)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.arcade-panel.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, path)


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


def systems():
    """Platforms with their own RetroArch config, with ROM counts and player binds."""
    names = {}
    try:
        for s in ET.parse(ES_SYSTEMS).getroot().findall("system"):
            if s.findtext("name"):
                names[s.findtext("name")] = s.findtext("fullname") or s.findtext("name")
    except (OSError, ET.ParseError):
        pass
    roms_dir = os.path.join(pwd.getpwnam(ARCADE_USER).pw_dir, "RetroPie", "roms")
    out = []
    for sid in sorted(os.listdir(CONFIGS)):
        cfg = os.path.join(CONFIGS, sid, "retroarch.cfg")
        if sid == "all" or not SYSTEM_RE.match(sid) or not os.path.isfile(cfg):
            continue
        try:
            roms = sum(1 for e_ in os.scandir(os.path.join(roms_dir, sid)) if not e_.name.startswith("."))
        except OSError:
            roms = 0
        values = ra_read(cfg)
        binds = {k: v for k, v in values.items() if SYSTEM_KEY_RE.match(k)}
        ports = {k: v for k, v in values.items() if re.match(r"input_player[1-4]_joypad_index$", k)}
        out.append({"id": sid, "name": names.get(sid, sid), "roms": roms, "binds": binds, "ports": ports})
    return out


def input_indices(dev):
    """How RetroArch (udev driver) and SDL (EmulationStation) number this device's buttons and axes."""
    caps = dev.capabilities(absinfo=True)
    keys = set(caps.get(e.EV_KEY, []))
    KEY_UP, KEY_DOWN, BTN_MISC, BTN_JOYSTICK, KEY_MAX = 103, 108, 0x100, 0x120, 0x2ff
    ra, n = {}, 0                         # udev_joypad.c: KEY_UP..KEY_DOWN, BTN_MISC.., 0.., KEY_DOWN+1..
    for rng in (range(KEY_UP, KEY_DOWN + 1), range(BTN_MISC, KEY_MAX), range(0, KEY_UP), range(KEY_DOWN + 1, BTN_MISC)):
        for c in rng:
            if c in keys and n < 64:
                ra[c] = n
                n += 1
    sdl, n = {}, 0                        # SDL linux joystick: BTN_JOYSTICK.., then 0..
    for rng in (range(BTN_JOYSTICK, KEY_MAX), range(0, BTN_JOYSTICK)):
        for c in rng:
            if c in keys:
                sdl[c] = n
                n += 1
    absinfo = dict(caps.get(e.EV_ABS, []))
    axes, ra_n, sdl_n = {}, 0, 0
    for c in sorted(absinfo):
        if 0x10 <= c <= 0x17:             # hats are separate
            continue
        info = absinfo[c]
        ra_i = None
        if c < 0x28 and info.max > info.min and ra_n < 32:   # RetroArch: below ABS_MISC, real range only
            ra_i, ra_n = ra_n, ra_n + 1
        axes[c] = {"ra": ra_i, "sdl": sdl_n, "min": info.min, "max": info.max}
        sdl_n += 1
    return ra, sdl, axes


def joysticks():
    """Joysticks in RetroArch's player order: udev lists them sorted by their sysfs path."""
    found = []
    for path in list_devices():
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        try:
            keys = dev.capabilities().get(e.EV_KEY, [])
            if not any(0x120 <= k <= 0x13f for k in keys):
                continue
            syspath = os.path.realpath("/sys/class/input/" + os.path.basename(path))
            found.append({"path": path, "name": dev.name, "dev": dev.phys or path, "syspath": syspath,
                          "virtual": "/virtual/" in syspath, "vid": dev.info.vendor, "pid": dev.info.product,
                          "buttons": len([k for k in keys if k >= 0x100])})
        finally:
            dev.close()
    found.sort(key=lambda d: d["syspath"])
    for port, d in enumerate(found):
        d["port"] = port
    return found


class Listener:
    """Streams presses on the cabinet's controls to the setup page, while it teaches or assigns.
    The encoders are grabbed meanwhile, so the presses do not also drive EmulationStation."""

    def __init__(self):
        self.devices, self.tasks, self.queue, self.owner = [], [], None, None

    async def start(self, owner):
        await self.stop()
        self.owner, self.queue = owner, asyncio.Queue(maxsize=200)
        for info in joysticks():
            if info["virtual"]:
                continue
            try:
                dev = InputDevice(info["path"])
                dev.grab()
            except OSError as ex:
                log.warning("cannot listen to %s: %s", info["path"], ex)
                continue
            self.devices.append(dev)
            self.tasks.append(asyncio.ensure_future(self._read(dev, info)))
        log.info("listening to %d controller(s) for the setup page", len(self.devices))
        return len(self.devices)

    async def stop(self, owner=None):
        if owner is not None and owner is not self.owner:
            return
        for t in self.tasks:
            t.cancel()
        for dev in self.devices:
            try:
                dev.ungrab()
            except OSError:
                pass
            dev.close()
        if self.devices:
            log.info("stopped listening to the controllers")
        self.devices, self.tasks, self.owner = [], [], None

    def _put(self, msg):
        if self.queue and not self.queue.full():
            self.queue.put_nowait(msg)

    async def _read(self, dev, info):
        ra_btn, sdl_btn, axes = input_indices(dev)
        base = {"dev": info["dev"], "name": info["name"], "port": info["port"]}
        state = {}
        try:
            async for ev in dev.async_read_loop():
                if ev.type == e.EV_KEY and ev.value in (0, 1) and ev.code in sdl_btn:
                    self._put({**base, "kind": "btn", "ra": ra_btn.get(ev.code), "sdl": sdl_btn[ev.code], "down": ev.value == 1})
                elif ev.type == e.EV_ABS and 0x10 <= ev.code <= 0x17:
                    hat, horiz = (ev.code - 0x10) // 2, ev.code % 2 == 0
                    new = {-1: "left" if horiz else "up", 1: "right" if horiz else "down"}.get(ev.value)
                    old = state.get(ev.code)
                    if old and old != new:
                        self._put({**base, "kind": "hat", "hat": hat, "dir": old, "down": False})
                    if new and new != old:
                        self._put({**base, "kind": "hat", "hat": hat, "dir": new, "down": True})
                    state[ev.code] = new
                elif ev.type == e.EV_ABS and ev.code in axes:
                    a = axes[ev.code]
                    half = (a["max"] - a["min"]) / 2 or 1
                    v = (ev.value - (a["min"] + half)) / half
                    old = state.get(ev.code)
                    new = "-" if v < -0.5 else "+" if v > 0.5 else (None if abs(v) < 0.3 else old)
                    if old and old != new:
                        self._put({**base, "kind": "axis", "ra": a["ra"], "sdl": a["sdl"], "dir": old, "down": False})
                    if new and new != old:
                        self._put({**base, "kind": "axis", "ra": a["ra"], "sdl": a["sdl"], "dir": new, "down": True})
                    state[ev.code] = new
        except (OSError, asyncio.CancelledError):
            pass


listener = Listener()


def cabinet_state():
    try:
        with open(CABINET_FILE) as f:
            layout = json.load(f)
    except (OSError, ValueError):
        layout = None
    try:
        backups = sorted((d for d in os.listdir(BACKUP_DIR) if BACKUP_RE.match(d)), key=_backup_order, reverse=True)
    except OSError:
        backups = []
    devices = [{k: d[k] for k in ("dev", "name", "port", "virtual", "vid", "pid", "buttons")} for d in joysticks()]
    return {"game": ra.running, "layout": layout, "devices": devices, "es": es_configs(),
            "profiles": profiles(), "systems": systems(), "backups": backups[:5]}


async def cabinet_get(request):
    if request.query.get("light"):                  # the setup page polls this: is a game running?
        return web.json_response({"game": ra.running})
    return web.json_response(await asyncio.get_running_loop().run_in_executor(None, cabinet_state))


async def cabinet_layout(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    body = await request.read()
    if len(body) > 200_000:
        return web.Response(status=413, text="layout too large")
    try:
        layout = json.loads(body)
        if not isinstance(layout, dict) or not isinstance(layout.get("controls"), list) or len(layout["controls"]) > 200:
            raise ValueError
    except ValueError:
        return web.Response(status=400, text="expected {\"controls\": [...]}")
    tmp = CABINET_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(layout, f)
    os.replace(tmp, CABINET_FILE)
    return web.json_response({"ok": True})


async def cabinet_listen(request):
    """Server-sent events: one message per press/release on the cabinet's controls."""
    if ra.running:
        return web.Response(status=409, text="a game is running")
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                       "X-Accel-Buffering": "no"})
    await resp.prepare(request)
    owner = object()
    count = await listener.start(owner)
    queue = listener.queue
    last_press = time.monotonic()
    try:
        await resp.write(f"event: ready\ndata: {json.dumps({'devices': count})}\n\n".encode())
        while listener.owner is owner and not ra.running:
            if request.transport is None or request.transport.is_closing():
                break                                      # the page is gone: give the cabinet back
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=1)
                await resp.write(f"data: {json.dumps(msg)}\n\n".encode())
                last_press = time.monotonic()
            except asyncio.TimeoutError:
                if time.monotonic() - last_press > LISTEN_IDLE:
                    await resp.write(b"event: idle\ndata: {}\n\n")
                    break                                  # nobody is teaching: the cabinet works normally again
                if int(time.monotonic()) % 2 == 0:
                    await resp.write(b": .\n\n")         # lets the proxy notice a closed page quickly
    except (ConnectionResetError, RuntimeError, asyncio.CancelledError):
        pass
    finally:
        await listener.stop(owner)
    return resp


async def cabinet_release(request):
    """The setup page left the teach/assign steps or closed: stop grabbing the cabinet now."""
    await listener.stop()
    return web.json_response({"ok": True})


def _validate_changes(data, es, profs, syss):
    """Returns (es_changes, profile_changes, system_changes) or raises ValueError."""
    es_ch, prof_ch, sys_ch = {}, {}, {}
    for name, inputs in (data.get("es") or {}).items():
        if name not in es or not isinstance(inputs, dict):
            raise ValueError(f"EmulationStation has no configuration for {name!r}; set it up there once first")
        for fn, inp in inputs.items():
            if fn not in ES_FUNCS:
                raise ValueError(f"unknown EmulationStation input {fn!r}")
            if inp is not None:
                if inp.get("type") not in ("button", "axis", "hat") or not all(isinstance(inp.get(k), int) and not isinstance(inp.get(k), bool) for k in ("id", "value")):
                    raise ValueError(f"bad input for {fn}")
                if not (0 <= inp["id"] < 64 and -1 <= inp["value"] <= 8):
                    raise ValueError(f"bad input for {fn}")
        es_ch[name] = inputs
    for name, binds in (data.get("profiles") or {}).items():
        if name not in profs or not isinstance(binds, dict):
            raise ValueError(f"no RetroArch profile for {name!r}")
        for k, v in binds.items():
            if not PROFILE_KEY_RE.match(k) or not isinstance(v, str) or not BIND_RE.match(v):
                raise ValueError(f"bad setting {k} = {v!r}")
        prof_ch[name] = binds
    known = {s["id"] for s in syss}
    for sid, binds in (data.get("systems") or {}).items():
        if sid not in known or not isinstance(binds, dict):
            raise ValueError(f"unknown platform {sid!r}")
        for k, v in binds.items():
            if not SYSTEM_KEY_RE.match(k) or not isinstance(v, str) or not BIND_RE.match(v):
                raise ValueError(f"bad setting {k} = {v!r}")
        sys_ch[sid] = binds
    return es_ch, prof_ch, sys_ch


def _backup(paths):
    base = stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while os.path.exists(os.path.join(BACKUP_DIR, stamp)):     # two saves in the same second
        n += 1
        stamp = f"{base}-{n}"
    folder = os.path.join(BACKUP_DIR, stamp)
    os.makedirs(folder, mode=0o700)
    manifest = []
    for i, p in enumerate(paths):
        shutil.copy2(p, os.path.join(folder, f"{i}.bak"))
        st = os.stat(p)
        manifest.append({"path": p, "file": f"{i}.bak", "uid": st.st_uid, "gid": st.st_gid, "mode": st.st_mode & 0o7777})
    with open(os.path.join(folder, "manifest.json"), "w") as f:
        json.dump(manifest, f)
    for old in sorted((d for d in os.listdir(BACKUP_DIR) if BACKUP_RE.match(d)), key=_backup_order)[:-KEEP_BACKUPS]:
        shutil.rmtree(os.path.join(BACKUP_DIR, old), ignore_errors=True)
    return stamp


def _es_render(es_ch):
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
    ET.indent(root, space="  ")
    return ('<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode").replace(" />", "/>") + "\n").encode()


def _apply(data):
    es, profs, syss = es_configs(), profiles(), systems()
    es_ch, prof_ch, sys_ch = _validate_changes(data, es, profs, syss)
    new = {}                                   # path -> new content; only files that really change
    for name, binds in prof_ch.items():
        new[os.path.join(JOYPAD_DIR, profs[name]["file"])] = binds
    for sid, binds in sys_ch.items():
        new[os.path.join(CONFIGS, sid, "retroarch.cfg")] = binds
    for path in list(new):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        out = ra_update(text, new[path])
        if out == text:
            del new[path]
        else:
            new[path] = out.encode()
    es_changed = False
    if es_ch:
        current = {n: es[n]["inputs"] for n in es_ch}
        if any(current[n].get(fn) != inp for n, inputs in es_ch.items() for fn, inp in inputs.items()):
            new[ES_INPUT] = _es_render(es_ch)
            es_changed = True
    if not new:
        return {"ok": True, "changed": [], "es_changed": False}
    stamp = _backup(list(new))
    for path, content in new.items():
        write_like(path, content)
    changed = [os.path.relpath(p, CONFIGS).replace(os.sep, "/") for p in new]
    log.info("cabinet controls saved (backup %s): %s", stamp, ", ".join(changed))
    return {"ok": True, "backup": stamp, "changed": changed, "es_changed": es_changed}


async def cabinet_apply(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if ra.running:
        return web.json_response({"error": "A game is running. RetroArch would overwrite the change when it quits; save after the game."}, status=409)
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        result = await asyncio.get_running_loop().run_in_executor(None, _apply, data)
    except ValueError as ex:
        return web.json_response({"error": str(ex)}, status=400)
    return web.json_response(result)


def _undo():
    try:
        latest = sorted((d for d in os.listdir(BACKUP_DIR) if BACKUP_RE.match(d)), key=_backup_order)[-1]
    except (OSError, IndexError):
        raise ValueError("there is no saved change to undo")
    folder = os.path.join(BACKUP_DIR, latest)
    with open(os.path.join(folder, "manifest.json")) as f:
        manifest = json.load(f)
    for item in manifest:
        if not os.path.realpath(item["path"]).startswith(os.path.realpath(CONFIGS) + os.sep):
            raise ValueError("backup points outside the RetroPie configs")
    for item in manifest:
        with open(os.path.join(folder, item["file"]), "rb") as f:
            data = f.read()
        tmp = item["path"] + ".arcade-panel.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.chown(tmp, item["uid"], item["gid"])
        os.chmod(tmp, item["mode"])
        os.replace(tmp, item["path"])
    shutil.rmtree(folder)
    log.info("cabinet controls: undid the save from %s", latest)
    return {"ok": True, "restored": latest, "es_changed": any(i["path"] == ES_INPUT for i in manifest)}


async def cabinet_undo(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if ra.running:
        return web.json_response({"error": "A game is running; undo after the game."}, status=409)
    try:
        return web.json_response(await asyncio.get_running_loop().run_in_executor(None, _undo))
    except ValueError as ex:
        return web.json_response({"error": str(ex)}, status=400)


def _es_pid():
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


async def cabinet_restart_es(request):
    """Restart EmulationStation the way its own menu does: a marker file, then end the program;
    RetroPie's loop around it starts it again and it reads the new controller configs."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if ra.running:
        return web.json_response({"error": "A game is running."}, status=409)
    pid = _es_pid()
    if not pid:
        return web.json_response({"error": "EmulationStation is not running."}, status=409)
    user = pwd.getpwnam(ARCADE_USER)
    fd = os.open("/tmp/es-restart", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    os.fchown(fd, user.pw_uid, user.pw_gid)
    os.close(fd)
    os.kill(pid, signal.SIGTERM)
    log.info("restarting EmulationStation (pid %d) for new controller settings", pid)
    return web.json_response({"ok": True})


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.makedirs(STATE_DIR, exist_ok=True)
    session_secret()
    if not load_users():
        log.warning("no panel accounts in %s yet: run  sudo arcade-panel-passwd USERNAME", LOGIN_FILE)
    app = web.Application(middlewares=[require_session])
    app.on_startup.append(watch_game)
    app.add_routes([
        web.get("/auth/check", auth_check), web.get("/auth/status", auth_status),
        web.post("/auth/login", auth_login), web.post("/auth/logout", auth_logout),
        web.get("/ws", ws_handler), web.get("/status", status),
        web.get("/api/audio", audio_get), web.post("/api/audio", audio_mute),
        web.post("/api/clientlog", client_log), web.get("/api/mjpeg", mjpeg),
        web.get("/api/cabinet", cabinet_get), web.put("/api/cabinet/layout", cabinet_layout),
        web.get("/api/cabinet/listen", cabinet_listen), web.post("/api/cabinet/apply", cabinet_apply),
        web.post("/api/cabinet/undo", cabinet_undo), web.post("/api/cabinet/restart-es", cabinet_restart_es),
        web.post("/api/cabinet/release", cabinet_release),
    ])
    web.run_app(app, host="127.0.0.1", port=8890, print=None)


if __name__ == "__main__":
    main()
