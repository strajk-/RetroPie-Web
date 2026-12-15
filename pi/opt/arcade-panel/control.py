#!/usr/bin/env python3
"""Arcade web gamepad: receives button/axis events over a WebSocket and injects them as a
virtual pad that copies the real arcade pad's identity (name and ids), so EmulationStation and
RetroArch already know its mapping. Listens on localhost only; Caddy provides the login in front of it.

The virtual pad exists only while at least one browser is connected (plus a short grace
period), so it never shows up as a permanent extra controller.

Machine settings come from /etc/default/arcade-panel (see arcade-panel.example next to it); the
defaults suit a Raspberry Pi 4 running RetroPie with a "Zero Delay" DragonRise USB encoder."""
import asyncio
import glob
import json
import logging
import os
import pwd
import re
import socket
import struct
from urllib.parse import urlparse

from aiohttp import web, WSMsgType
from evdev import AbsInfo, UInput, ecodes as e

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

    def active(self):
        return self.running and self.player in (1, 2)

    def button(self, name, down):
        if name in RETROPAD:
            if down:
                self._send(self.player, RETROPAD[name], True)
            else:                         # release on every player it may be held on
                for p in (1, 2):
                    if RETROPAD[name] in self.held[p]:
                        self._send(p, RETROPAD[name], False)

    def axis(self, name, value):
        if name not in RETROPAD_DIR:
            return
        for p in (1, 2):
            for rid in RETROPAD_DIR[name].values():
                if rid in self.held[p]:
                    self._send(p, rid, False)
        if value in (-1, 1):
            self._send(self.player, RETROPAD_DIR[name][value], True)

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
                ra.release_all()
                pad.release_all()
                ra.running = running
                game_info.update(read_game_info() if running else {"system": None, "emulator": None, "rom": None})
                log.info("game %s %s", "started" if running else "ended",
                         f"({game_info['system']}, {game_info['emulator']}: {game_info['rom']})" if running else "")
                await broadcast_state()
            await asyncio.sleep(1)
    app["game_watch"] = asyncio.ensure_future(loop())


def route_button(name, down):
    if down:
        (ra.button if ra.active() else pad.button)(name, True)
    else:                                 # releases go to both paths, so nothing stays pressed
        pad.button(name, False)
        ra.button(name, False)


def route_axis(name, value):
    if value != 0:
        if ra.active():
            pad.axis(name, 0)
            ra.axis(name, value)
        else:
            ra.axis(name, 0)
            pad.axis(name, value)
    else:
        pad.axis(name, 0)
        ra.axis(name, 0)


def same_origin(request):
    """Block cross-site WebSocket hijacking: a browser sends the cached login to any site."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    return urlparse(origin).netloc == request.host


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
                if kind == "btn":
                    route_button(str(data.get("b")), int(data.get("d")) == 1)
                elif kind == "axis":
                    route_axis(str(data.get("a")), int(data.get("v")))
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


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    app = web.Application()
    app.on_startup.append(watch_game)
    app.add_routes([
        web.get("/ws", ws_handler), web.get("/status", status),
        web.get("/api/audio", audio_get), web.post("/api/audio", audio_mute),
        web.post("/api/clientlog", client_log), web.get("/api/mjpeg", mjpeg),
    ])
    web.run_app(app, host="127.0.0.1", port=8890, print=None)


if __name__ == "__main__":
    main()
