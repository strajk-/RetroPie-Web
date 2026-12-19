#!/usr/bin/env python3
"""Arcade web panel: receives button/axis events over a WebSocket and injects them as a virtual pad
that copies a controller EmulationStation already knows (name and ids), so the menus understand it without
setup; in games it drives RetroArch directly. Listens on localhost only; Caddy sits in front of it.

The virtual pad exists only while at least one browser is connected (plus a short grace
period), so it never shows up as a permanent extra controller.

Machine settings come from /etc/default/arcade-panel (see arcade-panel.example next to it); without
them it finds the RetroPie user, the display and the audio output itself."""
import asyncio
import base64
import glob
import fcntl
import hashlib
import hmac
import io
import json
import logging
import os
import posixpath
import pwd
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import termios
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlparse

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # accounts.py next to this file
import accounts                                                    # noqa: E402
import devices                                                     # noqa: E402
import update                                                      # noqa: E402
import library                                                     # noqa: E402
import bcrypt                                                      # noqa: E402
from aiohttp import web, WSMsgType                                 # noqa: E402
from evdev import AbsInfo, InputDevice, UInput, ecodes as e, list_devices

def _user():
    """The user that runs EmulationStation: ARCADE_USER, else the owner of RetroPie's configs, else "pi"."""
    if os.environ.get("ARCADE_USER"):
        return os.environ["ARCADE_USER"]
    try:
        return pwd.getpwuid(os.stat("/opt/retropie/configs/all").st_uid).pw_name
    except (OSError, KeyError):
        return "pi"


ARCADE_USER = _user()                      # runs EmulationStation, owns the audio session
CONFIGS = os.environ.get("RETROPIE_CONFIGS", "/opt/retropie/configs")
ES_INPUT = os.path.join(CONFIGS, "all", "emulationstation", "es_input.cfg")
PAD_COPY = os.environ.get("ARCADE_PAD_COPY", "")   # deviceName of the controller to copy (default: automatic)
OWN_NAME = "Arcade Panel Pad"              # used when EmulationStation knows no joystick yet
# the panel's buttons -> EmulationStation's names for them (older configs call the shoulders pageup / pagedown)
ES_NAMES = {"a": ("a",), "b": ("b",), "x": ("x",), "y": ("y",), "start": ("start",), "select": ("select",),
            "l": ("leftshoulder", "pageup"), "r": ("rightshoulder", "pagedown"),
            "l2": ("lefttrigger",), "r2": ("righttrigger",), "l3": ("leftthumb",), "r3": ("rightthumb",),
            "up": ("up",), "down": ("down",), "left": ("left",), "right": ("right",)}
BUTTONS = ("a", "b", "x", "y", "l", "r", "l2", "r2", "l3", "r3", "start", "select")
AXES = ("x", "y")
DIRECTIONS = {"left": ("x", -1), "right": ("x", 1), "up": ("y", -1), "down": ("y", 1)}
AXIS_RANGE = 32767
SDL_AXIS_CODES = [c for c in range(0x40) if not 0x10 <= c <= 0x17]   # SDL numbers axes like this (hats apart)
DEFAULT_INPUTS = {                         # the own pad's layout: buttons 0-7, the stick on axes 0 / 1
    "a": ("button", 0, 1), "b": ("button", 1, 1), "x": ("button", 2, 1), "y": ("button", 3, 1),
    "leftshoulder": ("button", 4, 1), "rightshoulder": ("button", 5, 1), "select": ("button", 6, 1),
    "start": ("button", 7, 1), "up": ("axis", 1, -1), "down": ("axis", 1, 1), "left": ("axis", 0, -1),
    "right": ("axis", 0, 1)}
GRACE_SECONDS = 10

log = logging.getLogger("arcade-control")


def guid_ids(guid):
    """Bus, vendor, product and version from an SDL joystick GUID (SDL builds it from those). A GUID that holds
    part of the name instead (devices without ids) gives just the bus."""
    try:
        raw = bytes.fromhex(guid or "")
        bus, _crc, vendor, z1, product, z2, version, _ = struct.unpack("<8H", raw)
    except (ValueError, struct.error):
        return None
    if z1 or z2 or not (vendor or product):
        return {"bustype": bus or 0x03, "vendor": 0, "product": 0, "version": 0}
    return {"bustype": bus, "vendor": vendor, "product": product, "version": version}


def pad_identity():
    """Who the web controller pretends to be in EmulationStation: a copy of a joystick ES already has a
    config for (ARCADE_PAD_COPY, else the first one plugged in, in player order, else the first configured),
    so the menus understand it without any setup. ES finds configs by the controller's GUID, which SDL builds
    from the name and the ids copied here. With no joystick configured at all it is its own "Arcade Panel
    Pad": configure it once in ES (Start, Configure Input) with the web buttons.
    Returns {"name", "ids", "inputs": {es input name: (type, id, value)}}."""
    configs = es_configs()
    pick = PAD_COPY if PAD_COPY in configs else None
    if not pick:
        try:
            plugged = [j["name"] for j in joysticks() if not j["virtual"]]
        except OSError:
            plugged = []
        pick = next((n for n in plugged if n in configs), None) or next(iter(configs), None)
    if not pick:
        return {"name": OWN_NAME, "ids": {"bustype": 0x06, "vendor": 0, "product": 0, "version": 1},
                "inputs": dict(DEFAULT_INPUTS)}
    ids = guid_ids(configs[pick]["guid"]) or {"bustype": 0x03, "vendor": 0, "product": 0, "version": 0}
    inputs = {n: (i["type"], i["id"], i["value"]) for n, i in configs[pick]["inputs"].items()
              if i["type"] in ("button", "axis", "hat") and 0 <= i["id"] < 64}
    return {"name": pick, "ids": ids, "inputs": inputs}


class Pad:
    """The browser controller in EmulationStation: a virtual joystick (uinput) that exists while a browser is
    connected (plus a short grace period), so it never stays around as an extra controller."""

    def __init__(self):
        self.ui = None
        self.clients = 0
        self.timer = None
        self.held = set()                  # panel buttons and directions held down
        self.sent = {}                     # (type, code) -> value last written
        self.busy = False
        self.identity = None
        self.suppressed = False

    def suppress(self, on):
        """While the panel's copies stand in for the encoders (Takeover) the web pad stays away: as one more
        joystick it could take a copy's slot in RetroArch. Games get the web controller through the network pad."""
        self.suppressed = on
        if on:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self._destroy()
        elif self.clients and not self.ui:
            self._create()

    def _create(self):
        ident = pad_identity()
        inputs = ident["inputs"]
        buttons = max([i for t, i, _ in inputs.values() if t == "button"] + [7]) + 1
        axes = max([i for t, i, _ in inputs.values() if t == "axis"] + [1]) + 1
        hats = max([i for t, i, _ in inputs.values() if t == "hat"] + [-1]) + 1
        absinfo = [(code, AbsInfo(0, -AXIS_RANGE, AXIS_RANGE, 0, 0, 0)) for code in SDL_AXIS_CODES[:axes]]
        for h in range(min(hats, 4)):
            absinfo += [(e.ABS_HAT0X + 2 * h, AbsInfo(0, -1, 1, 0, 0, 0)), (e.ABS_HAT0Y + 2 * h, AbsInfo(0, -1, 1, 0, 0, 0))]
        # buttons on consecutive codes from BTN_JOYSTICK: SDL and RetroArch then both number them 0, 1, 2...
        cap = {e.EV_KEY: [e.BTN_JOYSTICK + i for i in range(buttons)], e.EV_ABS: absinfo}
        self.ui = UInput(cap, name=ident["name"], **ident["ids"])
        self.identity = ident
        self.sent = {}
        log.info("virtual pad created: a copy of %r (%04x:%04x)", ident["name"], ident["ids"]["vendor"], ident["ids"]["product"])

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
        if not self.ui and not self.suppressed:
            self._create()

    def disconnect(self):
        self.clients = max(0, self.clients - 1)
        if self.clients == 0:
            self.release_all()
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(GRACE_SECONDS, self._destroy)

    def _write(self):
        """Turn what is held into the copied controller's events, and write what changed."""
        state = {}
        for part in self.held:
            for es_name in ES_NAMES[part]:
                if es_name in self.identity["inputs"]:
                    kind, idx, value = self.identity["inputs"][es_name]
                    break
            else:
                continue
            if kind == "button":
                state[(e.EV_KEY, e.BTN_JOYSTICK + idx)] = 1
            elif kind == "axis":
                state[(e.EV_ABS, SDL_AXIS_CODES[idx])] = AXIS_RANGE if value > 0 else -AXIS_RANGE
            elif idx < 4:                  # hat: value is SDL's bit mask (1 up, 2 right, 4 down, 8 left)
                hx, hy = (e.EV_ABS, e.ABS_HAT0X + 2 * idx), (e.EV_ABS, e.ABS_HAT0Y + 2 * idx)
                state[hx] = state.get(hx, 0) + (1 if value & 2 else -1 if value & 8 else 0)
                state[hy] = state.get(hy, 0) + (1 if value & 4 else -1 if value & 1 else 0)
        changed = False
        for key in set(self.sent) | set(state):
            value = state.get(key, 0)
            if key[0] == e.EV_ABS and e.ABS_HAT0X <= key[1] <= e.ABS_HAT3Y:
                value = max(-1, min(1, value))          # left + right held together: centre
            if self.sent.get(key, 0) != value:
                self.ui.write(key[0], key[1], value)
                self.sent[key] = value
                changed = True
        if changed:
            self.ui.syn()

    def release_all(self):
        self.held.clear()
        if self.ui:
            self._write()

    def button(self, name, state):
        if not self.ui or name not in BUTTONS:
            return
        (self.held.add if state else self.held.discard)(name)
        self._write()

    def axis(self, name, value):
        """A d-pad axis: -1, 0 or 1 (x: left / right, y: up / down)."""
        if not self.ui or name not in AXES or value not in (-1, 0, 1):
            return
        for d, (axis, v) in DIRECTIONS.items():
            if axis == name:
                (self.held.add if value == v else self.held.discard)(d)
        self._write()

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
            (self.held.add if down else self.held.discard)(part)
            self._write()


pad = Pad()


# ----------------------------------------------------------------------------------------------
# In games: RetroArch puts the web pad on the next free player (P3), which 2-player games ignore,
# and it only takes gamepad hotkeys from player 1's controller. So while a game runs we feed
# RetroArch directly: Network RetroPad (UDP 55400 + player-1) for the chosen player, and network
# commands (UDP 55355) for quit/save/load. Both ports are firewalled to the Pi (arcade-firewall).
# Packet format from RetroArch 1.19.1 input_driver.h: struct remote_message {int port, device,
# index, id; uint16_t state;} = 20 bytes on this 32-bit ARM build.
RETROPAD = {"b": 0, "y": 1, "select": 2, "start": 3, "a": 8, "x": 9, "l": 10, "r": 11, "l2": 12, "r2": 13, "l3": 14, "r3": 15}
RETROPAD_DIR = {"x": {-1: 6, 1: 7}, "y": {-1: 4, 1: 5}}      # left/right, up/down
RA_COMMANDS = {"QUIT", "SAVE_STATE", "LOAD_STATE", "STATE_SLOT_PLUS", "STATE_SLOT_MINUS",
               "MENU_TOGGLE", "RESET", "PAUSE_TOGGLE"}
RA_CMD_PORT, RA_REMOTE_BASE, DEVICE_JOYPAD, DEVICE_ANALOG = 55355, 55400, 1, 5
# analog sticks: device 5, index 0 = left / 1 = right stick, id 0 = x / 1 = y, state = the int16 value
#
# RetroArch reads ONE of these messages per player per frame (input_driver_poll: a single recvfrom), and each
# changes one button or one stick axis. A browser reads a gamepad every few ms, so a stick being moved around
# sends far more than 60 a second: the rest used to wait in the socket's queue and came out seconds later (the
# character kept walking after the stick was let go), and past the queue's limit Linux dropped them, releases
# included. So each player's messages wait here and go one at a time, the next only once RetroArch has read the
# last (its socket's unread bytes, /proc/net/udp). Button changes keep their order and go first; for a stick
# axis only the newest value waits, so a stick never lags behind where it is.
_udp_fd = None


def ra_unread(port):
    """Bytes waiting unread in RetroArch's socket on this port (0 if it has none open)."""
    global _udp_fd
    tail = b":%04X 00000000:0000 " % port                # its listening socket: bound to the port, no peer
    try:
        if _udp_fd is None:
            _udp_fd = os.open("/proc/net/udp", os.O_RDONLY)
        data = os.pread(_udp_fd, 65536, 0)
    except OSError:
        _udp_fd = None
        return 0
    i = data.find(tail)
    if i < 0:
        return 0
    fields = data[i:data.find(b"\n", i)].split()       # local remote st tx_queue:rx_queue ...
    try:
        return int(fields[3].split(b":")[1], 16)
    except (IndexError, ValueError):
        return 0


class RetroArch:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.running = False
        self.player = 1                  # 1 or 2 = drive that player in games; 0 = extra pad (old behaviour)
        self.held = {1: set(), 2: set()}
        self.sticks = {}                 # (player, stick) -> (x, y) sent
        # waiting for RetroArch to take them (see ra_unread): per player
        self.btn_queue = {1: [], 2: []}  # button changes, in order: (id, down)
        self.axes_new = {1: {}, 2: {}}   # (stick, axis) -> newest value not sent yet, oldest change first
        self.axes_sent = {1: {}, 2: {}}  # (stick, axis) -> value last sent
        self.senders = {}                # player -> task sending them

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
        (self.held[player].add if down else self.held[player].discard)(rid)
        self.btn_queue[player].append((rid, down))
        self._wake(player)

    def _wake(self, player):
        if player in self.senders:
            return
        try:
            self.senders[player] = asyncio.get_running_loop().create_task(self._sender(player))
        except RuntimeError:              # no event loop (shutting down): send what waits at once
            while self._send_next(player):
                pass

    async def _sender(self, player):
        port = RA_REMOTE_BASE + player - 1
        try:
            while True:
                waited = 0.0
                while ra_unread(port) and waited < 2.0:   # it has not read the last one yet (paused, a slow frame)
                    await asyncio.sleep(0.004)
                    waited += 0.004
                if not self._send_next(player):
                    return
        finally:
            self.senders.pop(player, None)

    def _send_next(self, player):
        """Send the next waiting message of this player: a button change first, else the stick axis that changed
        first. False if nothing waits."""
        if self.btn_queue[player]:
            rid, down = self.btn_queue[player].pop(0)
            pkt = struct.pack("<iiiiHxx", player - 1, DEVICE_JOYPAD, 0, rid, 1 if down else 0)
        elif self.axes_new[player]:
            key = next(iter(self.axes_new[player]))
            value = self.axes_new[player].pop(key)
            self.axes_sent[player][key] = value
            pkt = struct.pack("<iiiiHxx", player - 1, DEVICE_ANALOG, key[0], key[1], value & 0xFFFF)
        else:
            return False
        try:
            self.sock.sendto(pkt, ("127.0.0.1", RA_REMOTE_BASE + player - 1))
        except OSError:
            pass
        return True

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

    def stick(self, player, stick, x, y):
        """An analog stick of player 1 or 2 (values -32767..32767); only what changed is sent."""
        waiting, sent = self.axes_new[player], self.axes_sent[player]
        for axis, new in enumerate((x, y)):
            key = (stick, axis)
            if new == sent.get(key, 0):
                waiting.pop(key, None)            # back where RetroArch has it: nothing to send
            elif key in waiting:
                waiting[key] = new                # keeps its place in the line, with the newest value
            else:
                waiting[key] = new
        if waiting:
            self._wake(player)
        if x or y:
            self.sticks[(player, stick)] = (x, y)
        else:
            self.sticks.pop((player, stick), None)

    def release_all(self):
        for p in (1, 2):
            for rid in list(self.held[p]):
                self._send(p, rid, False)
        for player, stick in list(self.sticks):
            self.stick(player, stick, 0, 0)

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
    return json.dumps({"t": "state", "game": ra.running, "player": ra.player, **game_info,
                       "busy": busy["text"], "busyFor": round(time.monotonic() - busy["since"], 1) if busy["text"] else 0})


# ---------------------------------------------------------------------------------------------- what the arcade is doing
# Starting a game, switching, going back to EmulationStation: the screen is black or the stream is restarting
# for a few seconds. Every page covers the picture with what is being done, so nobody wonders whether it hangs.
busy = {"text": None, "since": 0.0}
_busy_task = None
ES_COMM = "emulationstatio"           # /proc comm and the DRM client list cut names to 15 characters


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


def game_on_screen():
    owner = display_owner()
    if owner is None:
        return RetroArch.game_running()
    return bool(owner) and owner != ES_COMM


def es_on_screen():
    owner = display_owner()
    if owner is None:
        return _es_pid() is not None and not RetroArch.game_running()
    return owner == ES_COMM


def after_change(check):
    """check() once it has been false: for a restart, where the old program is still on screen at first."""
    seen = {"gone": False}

    def done():
        if not check():
            seen["gone"] = True
            return False
        return seen["gone"]
    return done


def game_name(rom):
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", rom or "").strip() or "the game"


def _show_busy(text):
    if text != busy["text"]:
        busy.update(text=text, since=time.monotonic())
        asyncio.ensure_future(broadcast_state())


def busy_steps(*steps):
    """Tell every page what the arcade is doing. Each step is (text, until, timeout): the text shows until
    until() is true (checked twice a second) or timeout seconds have passed, then the next step; after the last
    one, nothing. until None: the text stays until the next call. busy_steps() clears it."""
    global _busy_task
    if _busy_task is not None:
        _busy_task.cancel()
        _busy_task = None
    if not steps:
        _show_busy(None)
        return
    _show_busy(steps[0][0])
    _busy_task = asyncio.ensure_future(_run_busy(steps))


async def _run_busy(steps):
    global _busy_task
    for text, until, timeout in steps:
        _show_busy(text)
        if until is None:
            return
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            await asyncio.sleep(0.5)
            try:
                if await run_blocking(until):
                    break
            except Exception:
                log.exception("busy check")
                break
    _show_busy(None)
    _busy_task = None


def quitting_steps():
    """RetroArch's QUIT was sent: the game closes, then EmulationStation is back (or play.sh's next game)."""
    return ((f"Closing {game_name(game_info['rom'])}…", lambda: not RetroArch.game_running(), 20),
            ("Going back to EmulationStation…", es_on_screen, 40))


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
        await takeover.recover()
        while True:
            running = await asyncio.get_running_loop().run_in_executor(None, RetroArch.game_running)
            if running != ra.running:
                if running:
                    await listener.stop()         # give the encoders back to RetroArch at once
                else:
                    await takeover.stop()         # its end hook did not run (or there is none)
                ra.release_all()
                pad.release_all()
                ra.running = running
                game_info.update(read_game_info() if running else {"system": None, "emulator": None, "rom": None})
                log.info("game %s %s", "started" if running else "ended",
                         f"({game_info['system']}, {game_info['emulator']}: {game_info['rom']})" if running else "")
                if busy["text"] is None:          # not started or ended from the panel (that says so itself)
                    if running and not await run_blocking(game_on_screen):
                        busy_steps((f"Starting {game_name(game_info['rom'])}…", game_on_screen, 30))
                    elif not running and not await run_blocking(es_on_screen):
                        busy_steps(("Going back to EmulationStation…", es_on_screen, 40))
                await broadcast_state()
            await asyncio.sleep(1)
    app["game_watch"] = asyncio.ensure_future(loop())


# MediaMTX tells browsers the Pi's addresses for the low-latency stream (WebRTC) as they were when it started:
# its UDP socket keeps the list of interfaces it read then. After a switch from Wi-Fi to Ethernet, or when it
# started before the Pi had an address, browsers would only be offered addresses the Pi no longer has. So when a
# new address appears and stays, MediaMTX is restarted (the stream drops for a moment). An address that merely
# goes away needs nothing: browsers skip it.
ADDR_POLL = 5        # seconds between looks at the addresses
ADDR_SETTLE = 2      # looks in a row with the same addresses before acting (a switch passes through steps)
BOOT_WINDOW = 180    # started this soon after boot: restart MediaMTX once the first addresses are there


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


def seconds_since_boot():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return float(BOOT_WINDOW)


async def restart_mediamtx(why):
    log.info("network addresses %s: restarting MediaMTX so the low-latency stream offers them", why)
    try:
        proc = await asyncio.create_subprocess_exec("systemctl", "try-restart", "mediamtx.service",
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(proc.communicate(), 30)
        if proc.returncode:
            log.warning("restarting MediaMTX failed: %s", err.decode(errors="replace").strip())
    except (OSError, asyncio.TimeoutError) as e:
        log.warning("restarting MediaMTX failed: %s", e)


async def watch_addresses(app):
    async def loop():
        # the addresses MediaMTX offers, as far as known (soon after boot: unknown, so it is restarted once)
        offered = None if seconds_since_boot() < BOOT_WINDOW else await ipv4_addresses()
        seen, looks = None, 0
        while True:
            await asyncio.sleep(ADDR_POLL)
            now = await ipv4_addresses()
            if not now or (offered is not None and now <= offered):   # no network now, or nothing new
                seen, looks = None, 0
                continue
            looks = looks + 1 if now == seen else 1
            seen = now
            if looks < ADDR_SETTLE:
                continue
            await restart_mediamtx(" ".join(sorted(now)) if offered is None else
                                   f"{' '.join(sorted(offered)) or 'none'} -> {' '.join(sorted(now))}")
            offered, seen, looks = now, None, 0
    app["address_watch"] = asyncio.ensure_future(loop())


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


def route_stick(stick, x, y, player):
    """Analog sticks only matter in games (RetroArch's network pad); in the menus the browser sends the D-pad."""
    if ra.drives(player):
        ra.stick(player, stick, x, y)
    else:
        for p in (1, 2):
            if (p, stick) in ra.sticks:
                ra.stick(p, stick, 0, 0)


def probe_reply(data, kind, player):
    """The Controls page's answer: where a press goes on the arcade, by the same rules as route_button and friends,
    and whether that destination knows the button."""
    if kind == "stick":
        to = f"p{player}" if ra.drives(player) else "none"            # sticks only drive games
        known = int(data.get("s", -1)) in (0, 1)
    else:
        to = f"p{player}" if ra.drives(player) else ("extra" if ra.running else "menu")
        if kind == "btn":
            name = str(data.get("b"))
            known = name in (RETROPAD if to.startswith("p") else BUTTONS)
        else:
            known = str(data.get("a")) in AXES and int(data.get("v", 9)) in (-1, 0, 1)
    pid = data.get("probe")
    return {"t": "probe", "id": pid if isinstance(pid, int) and not isinstance(pid, bool) else None, "kind": kind,
            "b": data.get("b"), "a": data.get("a"), "v": data.get("v"), "d": data.get("d"), "s": data.get("s"),
            "x": data.get("x"), "y": data.get("y"), "to": to, "known": known, "sent": not data.get("dry"),
            "game": ra.running}


def same_origin(request):
    """Block cross-site requests: a browser sends the session cookie along with them."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    return urlparse(origin).netloc == request.host


# ----------------------------------------------------------------------------------------------
# Login. The panel has its own sign-in page (www/login.html). Caddy asks /auth/check before every
# request (forward_auth): a valid session cookie lets the request through, anything else is sent to
# /login. Accounts live in LOGIN_FILE, one "username bcrypt-hash role [must-change]" line each, written by
# arcade-panel-passwd and the Users page (www/users.html).
#   Roles: "admin" may do everything; "user" everything except the admin pages and APIs (ADMIN_PAGES,
#   ADMIN_API: the cabinet controls, the user list, the panel's appearance and the System page). A line without a role was written before roles
#   existed and counts as admin, so those accounts keep the access they had.
#   "must-change" marks a one-time password: until it is replaced, that account can only choose a new one.
# A session is a signed cookie; changing a password signs that user out everywhere.
# Devices paired through the app (DEVICES_FILE, see "Devices" below) sign in with a key instead of a password; their
# sessions are signed with that key's hash, so unpairing one signs it out at once.
LOGIN_FILE = accounts.LOGIN_FILE
STATE_DIR = os.environ.get("STATE_DIRECTORY", "/var/lib/arcade-panel")    # set by systemd StateDirectory=
COOKIE = "arcade_session"
REMEMBER_SECONDS = 30 * 24 * 3600         # "keep me signed in"
SESSION_SECONDS = 12 * 3600               # otherwise: until the browser closes, at most 12 hours
USER_RE, ROLES = accounts.USER_RE, accounts.ROLES
ADMIN_PAGES = ("/setup.html", "/users.html", "/devices.html", "/appearance.html", "/system.html")
ADMIN_API = ("/api/cabinet", "/api/users", "/api/devices", "/api/appearance", "/api/system")
FAIL_LIMIT, FAIL_WINDOW, LOCK_SECONDS = 5, 600, 60     # 5 wrong passwords in 10 min -> wait a minute
_users = {"mtime": None, "users": {}}
_failures = {}
_secret = None
_dummy_hash = None


def load_users():
    """{username: {"hash", "role", "change"}}; re-read whenever the file changes. Treat as read-only."""
    try:
        mtime = os.stat(LOGIN_FILE).st_mtime_ns
    except OSError:
        return {}
    if mtime != _users["mtime"]:
        _users.update(mtime=mtime, users=accounts.read(LOGIN_FILE))
    return _users["users"]


def users_copy():
    return {name: dict(acct) for name, acct in load_users().items()}


def save_users(users):
    """Write all accounts back, atomically and readable by root only."""
    try:
        accounts.write(users, LOGIN_FILE)
    except OSError as e:
        log.error("could not write the accounts (%s): %s", LOGIN_FILE, e)
        raise web.HTTPInternalServerError(text=json.dumps({"error": "The accounts could not be saved on the arcade "
                                          f"({e.strerror or e}). See: journalctl -u arcade-control"}),
                                          content_type="application/json")
    _users.update(mtime=os.stat(LOGIN_FILE).st_mtime_ns, users=users)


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


def make_session(user, hashed, seconds, scope=""):
    """user:expiry[:scope]:signature. The scope "pad" (a phone signed in with a QR code) is signed with the
    rest, so it can be neither added nor removed."""
    body = f"{user}:{int(time.time()) + seconds}" + (f":{scope}" if scope else "")
    return f"{body}:{_sign(user, hashed, body)}"


def set_session_cookie(resp, request, user, hashed, seconds, remember, scope=""):
    # written by hand: aiohttp before 3.7 (Debian 10, the official RetroPie image) has no samesite option
    cookie = f"{COOKIE}={make_session(user, hashed, seconds, scope)}; Path=/; HttpOnly; SameSite=Lax"
    if remember:
        cookie += f"; Max-Age={seconds}"
    if request.headers.get("X-Forwarded-Proto") == "https":
        cookie += "; Secure"
    resp.headers.add("Set-Cookie", cookie)


def session_account(request):
    """(username, account) of the signed-in user, or (None, None). Includes accounts that still have to
    replace a one-time password (account["change"]): check that before letting a request through.
    A phone signed in with a QR code gets the account as a regular user (role "user", "controller": True).
    A paired device (scope "device") gets "<its name> (device)", which no account name can be, and an account with
    "device": its id; a phone signed in with that device's QR code (scope "devpad") the same as a regular user."""
    parts = request.cookies.get(COOKIE, "").split(":")
    if len(parts) == 3:
        user, expires, sig = parts
        scope = ""
    elif len(parts) == 4 and parts[2] in ("pad", "device", "devpad"):
        user, expires, scope, sig = parts
    else:
        return None, None
    try:
        expires = int(expires)
    except ValueError:
        return None, None
    if scope in ("device", "devpad"):
        dev = load_devices().get(user)
        body = f"{user}:{expires}:{scope}"
        if not dev or expires < time.time() or not hmac.compare_digest(_sign(user, dev["key"], body), sig):
            return None, None
        acct = {"hash": dev["key"], "role": dev["role"], "change": False, "device": user, "name": dev["name"]}
        if scope == "devpad":
            acct.update(role="user", controller=True)
        return f"{dev['name']} (device)", acct
    acct = load_users().get(user)
    if not acct or expires < time.time():
        return None, None
    body = f"{user}:{expires}" + (f":{scope}" if scope else "")
    if not hmac.compare_digest(_sign(user, acct["hash"], body), sig):
        return None, None
    if scope == "pad":
        acct = dict(acct, role="user", controller=True)
    return user, acct


def is_admin_path(path):
    """True for the pages and APIs only administrators may use. The path is decoded and normalised first,
    so that /setup%2Ehtml or //api//cabinet/ cannot slip past."""
    p = posixpath.normpath(re.sub(r"/+", "/", "/" + unquote(path.split("?", 1)[0])))
    return p in ADMIN_PAGES or any(p == a or p.startswith(a + "/") for a in ADMIN_API)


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


hash_password, password_problem, one_time_password = accounts.hash_password, accounts.password_problem, accounts.one_time_password


async def run_blocking(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def client_ip(request):
    return request.headers.get("X-Forwarded-For", request.remote or "?").split(",")[-1].strip()


def locked_for(ip):
    """Seconds this address must still wait after too many wrong passwords (0 = may try)."""
    now = time.monotonic()
    recent = [t for t in _failures.get(ip, []) if now - t < FAIL_WINDOW]
    if len(recent) >= FAIL_LIMIT and now - recent[-1] < LOCK_SECONDS:
        return int(LOCK_SECONDS - (now - recent[-1])) + 1
    return 0


def note_failure(ip):
    now = time.monotonic()
    _failures[ip] = ([t for t in _failures.get(ip, []) if now - t < FAIL_WINDOW] + [now])[-FAIL_LIMIT:]


FORBIDDEN_PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="color-scheme" content="dark">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Administrators only · Arcade</title>
<body style="margin:0;box-sizing:border-box;min-height:100vh;display:grid;place-items:center;background:#0f1115;color:#e9ecf1;
font:15px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif;text-align:center;padding:20px">
<p>Only administrators of the panel can open this page.<br><a href="/" style="color:#ff6a5c">Back to the panel</a></p>
</body></html>"""


async def auth_check(request):
    """Caddy's forward_auth asks this before every request: 2xx lets it through, anything else is
    returned to the browser. Pages go to the login page; everything else just gets 401 / 403."""
    uri = request.headers.get("X-Forwarded-Uri", "/")
    method = request.headers.get("X-Forwarded-Method", "GET")
    page = method == "GET" and not uri.startswith(("/api/", "/ws", "/video/", "/hls/"))
    nxt = "" if uri in ("/", "") else "next=" + quote(uri, safe="")
    user, acct = session_account(request)
    if acct and acct["change"]:              # signed in with a one-time password: choose a new one first
        if page:
            return web.Response(status=302, headers={"Location": "/login?change=1" + ("&" + nxt if nxt else ""),
                                                     "Cache-Control": "no-store"})
        return web.Response(status=401, text="choose a new password first")
    if not acct:
        if page:
            return web.Response(status=302, headers={"Location": "/login" + ("?" + nxt if nxt else ""),
                                                     "Cache-Control": "no-store"})
        return web.Response(status=401, text="sign in first")
    if acct["role"] != "admin" and is_admin_path(uri):
        if page:
            return web.Response(status=403, text=FORBIDDEN_PAGE, content_type="text/html",
                                headers={"Cache-Control": "no-store"})
        return web.Response(status=403, text="administrators only")
    return web.Response(status=200)


async def auth_status(request):
    user, acct = session_account(request)
    if not acct:
        return web.json_response({"user": None}, status=401)
    return web.json_response({"user": acct.get("name") or user, "role": acct["role"], "mustChange": acct["change"],
                              "controller": bool(acct.get("controller")),    # a phone signed in with the QR code
                              "device": bool(acct.get("device")),            # a TV or phone paired through the app
                              "version": await run_blocking(update.installed)})   # for the About window


async def auth_login(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    ip = client_ip(request)
    wait = locked_for(ip)
    if wait:
        return web.json_response({"error": f"Too many wrong passwords. Try again in {wait} s."}, status=429)
    try:
        data = await request.json()
        user, password = str(data["user"]).strip(), str(data["password"])
        remember = data.get("remember") is True
    except (ValueError, KeyError, TypeError, AttributeError):
        return web.json_response({"error": "Fill in your username and password."}, status=400)
    acct = load_users().get(user) if USER_RE.fullmatch(user) and len(password) <= 1024 else None
    hashed = acct["hash"] if acct else None
    if not await run_blocking(check_password, password, hashed):
        note_failure(ip)
        log.warning("failed login for %r from %s", user[:32], ip)
        await asyncio.sleep(1)
        return web.json_response({"error": "Wrong username or password."}, status=401)
    _failures.pop(ip, None)
    resp = web.json_response({"user": user, "role": acct["role"], "mustChange": acct["change"]})
    set_session_cookie(resp, request, user, hashed, REMEMBER_SECONDS if remember else SESSION_SECONDS, remember)
    log.info("%s signed in from %s%s", user, ip, " (one-time password)" if acct["change"] else "")
    return resp


async def auth_logout(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    resp = web.json_response({"user": None})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def auth_password(request):
    """Change your own password: {current, password}. Also how a one-time password gets replaced."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    user, acct = session_account(request)
    if not acct:
        return web.json_response({"error": "Sign in first."}, status=401)
    if acct.get("controller"):
        return web.json_response({"error": "A phone signed in with a QR code cannot change the password."}, status=403)
    if acct.get("device"):
        return web.json_response({"error": "A paired device has no password to change."}, status=403)
    ip = client_ip(request)
    wait = locked_for(ip)
    if wait:
        return web.json_response({"error": f"Too many wrong passwords. Try again in {wait} s."}, status=429)
    try:
        data = await request.json()
        current, new = str(data["current"]), str(data["password"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return web.json_response({"error": "Fill in your current and your new password."}, status=400)
    problem = password_problem(new)
    if problem:
        return web.json_response({"error": problem}, status=400)
    if len(current) > 1024 or not await run_blocking(check_password, current, acct["hash"]):
        note_failure(ip)
        await asyncio.sleep(1)
        return web.json_response({"error": "Your current password is wrong."}, status=401)
    if new == current:
        return web.json_response({"error": "Choose a password that differs from the current one."}, status=400)
    hashed = await run_blocking(hash_password, new)
    users = users_copy()
    if user not in users:
        return web.json_response({"error": "This account was just removed."}, status=410)
    users[user].update(hash=hashed, change=False)
    save_users(users)
    # the old cookie no longer matches the new hash: give this browser a new one, valid as long as the old
    expires = int(request.cookies[COOKIE].rsplit(":", 2)[1])
    left = max(60, expires - int(time.time()))
    resp = web.json_response({"user": user, "role": users[user]["role"], "mustChange": False})
    set_session_cookie(resp, request, user, hashed, left, left > SESSION_SECONDS)
    log.info("%s changed their password", user)
    return resp


# ---- the Users page (administrators only: see ADMIN_API)
def users_list():
    return [{"name": n, "role": a["role"], "mustChange": a["change"]}
            for n, a in sorted(load_users().items(), key=lambda kv: kv[0].lower())]


admins = accounts.admins


def user_error(text, status=400):
    return web.json_response({"error": text}, status=status)


async def users_get(request):
    you, _ = session_account(request)
    return web.json_response({"users": users_list(), "you": you})


async def users_add(request):
    """{name, role, password}: without a password the account gets a one-time password, returned once."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    try:
        data = await request.json()
        name, role, password = str(data["name"]).strip(), str(data["role"]), str(data.get("password") or "")
    except (ValueError, KeyError, TypeError, AttributeError):
        return user_error("Fill in a name and a role.")
    if not USER_RE.fullmatch(name):
        return user_error("Names may use letters, digits and _ . - (at most 32 characters).")
    if role not in ROLES:
        return user_error("Unknown role.")
    otp = None
    if password:
        problem = password_problem(password)
        if problem:
            return user_error(problem)
    else:
        password = otp = one_time_password()
    hashed = await run_blocking(hash_password, password)
    users = users_copy()
    if name in users:
        return user_error(f"There is already a user called {name}.", 409)
    users[name] = {"hash": hashed, "role": role, "change": otp is not None}
    save_users(users)
    log.info("%s added %s user %s", you, role, name)
    return web.json_response({"users": users_list(), "oneTimePassword": otp})


async def users_change(request):
    """{role} and / or {password} or {oneTime: true} for another account."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    name = request.match_info["name"]
    try:
        data = await request.json()
        role = data.get("role")
        password = str(data.get("password") or "")
        one_time = data.get("oneTime") is True
    except (ValueError, TypeError, AttributeError):
        return user_error("Bad request.")
    if name == you:
        return user_error("You can't change your own account here: use Change password in the panel's menu.")
    if role is not None and role not in ROLES:
        return user_error("Unknown role.")
    if password:
        problem = password_problem(password)
        if problem:
            return user_error(problem)
    otp = one_time_password() if one_time else None
    hashed = await run_blocking(hash_password, otp or password) if (otp or password) else None
    users = users_copy()
    if name not in users:
        return user_error(f"There is no user called {name}.", 404)
    acct = users[name]
    if role is not None and role != acct["role"]:
        if acct["role"] == "admin" and admins(users) == 1:
            return user_error("That is the last administrator; make someone else one first.")
        acct["role"] = role
        log.info("%s made %s %s", you, name, "an administrator" if role == "admin" else "a regular user")
    if hashed:
        acct.update(hash=hashed, change=otp is not None)
        log.info("%s reset the password of %s%s", you, name, " (one-time)" if otp else "")
    save_users(users)
    return web.json_response({"users": users_list(), "oneTimePassword": otp})


async def users_delete(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    name = request.match_info["name"]
    if name == you:
        return user_error("You can't remove your own account.")
    users = users_copy()
    if name not in users:
        return user_error(f"There is no user called {name}.", 404)
    if users[name]["role"] == "admin" and admins(users) == 1:
        return user_error("That is the last administrator.")
    del users[name]
    save_users(users)
    log.info("%s removed user %s", you, name)
    return web.json_response({"users": users_list()})


# ---- Devices: TVs, phones and tablets paired through the app (android/ in the repository), managed on the Devices
# page (www/devices.html, administrators only).
#   1. The app asks to pair (POST /auth/pair) and shows the 4-digit code it gets. It keeps the request id to itself.
#   2. An administrator enters that code on the Devices page (or turns the device down there).
#   3. The app collects its key, once (GET /auth/pair/<request>), and from then on opens the panel signed in
#      (GET /auth/device, the key in the Authorization header). The arcade keeps only the key's hash (devices.py).
# Pairing always makes a regular user; the Devices page can give a device the administrator role later. Unpairing
# signs the device out at once, with the phones it signed in with its QR code.
DEVICES_FILE = devices.DEVICES_FILE
PAIR_SECONDS = 300                        # how long a code works (the app shows the countdown)
PAIR_WAITING_MAX, PAIR_PER_ADDRESS = 10, 3
_devices = {"mtime": None, "devices": {}}
_pairing = {}   # request -> {"pin", "handle" (names it on the Devices page), "name", "model", "ip", "asked", "expires",
                #             "status": waiting | paired | refused, and once paired "id", "key"}


def load_devices():
    """{id: device} (devices.py); re-read whenever the file changes. Treat as read-only."""
    try:
        mtime = os.stat(DEVICES_FILE).st_mtime_ns
    except OSError:
        return {}
    if mtime != _devices["mtime"]:
        _devices.update(mtime=mtime, devices=devices.read(DEVICES_FILE))
    return _devices["devices"]


def save_devices(devs):
    try:
        devices.write(devs, DEVICES_FILE)
    except OSError as e:
        log.error("could not write the devices (%s): %s", DEVICES_FILE, e)
        raise web.HTTPInternalServerError(text=json.dumps({"error": "The devices could not be saved on the arcade "
                                          f"({e.strerror or e}). See: journalctl -u arcade-control"}),
                                          content_type="application/json")
    _devices.update(mtime=os.stat(DEVICES_FILE).st_mtime_ns, devices=devs)


def device_by_key(key):
    """(id, device) that this key belongs to, or (None, None)."""
    if not key or len(key) > 200:
        return None, None
    h = devices.key_hash(key)
    for i, d in load_devices().items():
        if hmac.compare_digest(d["key"], h):
            return i, d
    return None, None


def bearer(request):
    auth = request.headers.get("Authorization", "")
    return auth[7:].strip() if auth[:7].lower() == "bearer " else ""


def pairing_prune():
    now = time.time()
    for req in [r for r, v in _pairing.items() if v["expires"] < now - 60]:   # a minute more to collect the answer
        del _pairing[req]


def pairing_waiting():
    now = time.time()
    return [v for v in _pairing.values() if v["status"] == "waiting" and v["expires"] > now]


async def auth_pair_new(request):
    """POST /auth/pair (public, the app): {name, model} -> {request, pin, seconds}."""
    if request.content_type != "application/json":    # a web page can't send this to another site without asking
        return web.json_response({"error": "Send JSON."}, status=415)
    ip = client_ip(request)
    wait = locked_for(ip)
    if wait:
        return web.json_response({"error": f"Too many tries. Try again in {wait} s."}, status=429)
    try:
        data = await request.json()
        name, model = devices.clean_name(data.get("name")), devices.clean_name(data.get("model"))
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"error": "Bad request."}, status=400)
    pairing_prune()
    waiting = pairing_waiting()
    if len(waiting) >= PAIR_WAITING_MAX or sum(v["ip"] == ip for v in waiting) >= PAIR_PER_ADDRESS:
        return web.json_response({"error": "Too many devices are waiting to pair. Try again in a few minutes."}, status=429)
    used = {v["pin"] for v in waiting}
    while True:
        pin = f"{secrets.randbelow(10000):04d}"
        if pin not in used:
            break
    now, req = time.time(), secrets.token_urlsafe(24)
    _pairing[req] = {"pin": pin, "handle": secrets.token_hex(4), "name": name or model or "A device", "model": model,
                     "ip": ip, "asked": now, "expires": now + PAIR_SECONDS, "status": "waiting"}
    log.info("%s asks to pair (%s, from %s)", _pairing[req]["name"], model or "unknown model", ip)
    return web.json_response({"request": req, "pin": pin, "seconds": PAIR_SECONDS}, headers={"Cache-Control": "no-store"})


async def auth_pair_state(request):
    """GET /auth/pair/<request> (the app, every second or two): {"status": "waiting", "left"},
    {"status": "paired", "id", "key", "name", "role"} (only once: the key is never given out again),
    {"status": "refused"} or {"status": "expired"}."""
    pairing_prune()
    req = request.match_info["request"]
    v = _pairing.get(req)
    headers = {"Cache-Control": "no-store"}
    if not v:
        return web.json_response({"status": "expired"}, headers=headers)
    if v["status"] == "paired":
        del _pairing[req]
        return web.json_response({"status": "paired", "id": v["id"], "key": v["key"], "name": v["name"], "role": "user"},
                                 headers=headers)
    if v["status"] == "refused" or v["expires"] <= time.time():
        del _pairing[req]
        return web.json_response({"status": v["status"] if v["status"] == "refused" else "expired"}, headers=headers)
    return web.json_response({"status": "waiting", "left": int(v["expires"] - time.time())}, headers=headers)


async def auth_pair_cancel(request):
    """DELETE /auth/pair/<request> (the app): it no longer shows the code."""
    v = _pairing.get(request.match_info["request"])
    if v and v["status"] == "waiting":
        del _pairing[request.match_info["request"]]
    return web.json_response({"ok": True})


SAFE_NEXT = re.compile(r"/(?![/\\])[^\s\\]*")


async def auth_device(request):
    """GET /auth/device?next=/path (the app, its key in the Authorization header): signs this device in, then goes
    on to the panel. A key the arcade does not know (the device was unpaired) goes to /login?device=unpaired,
    which the app recognises."""
    ip = client_ip(request)
    nxt = request.query.get("next", "/")
    if not SAFE_NEXT.fullmatch(nxt):
        nxt = "/"
    i, d = (None, None) if locked_for(ip) else device_by_key(bearer(request))
    if not d:
        note_failure(ip)
        return web.Response(status=303, headers={"Location": "/login?device=unpaired", "Cache-Control": "no-store"})
    devs = {k: dict(v) for k, v in load_devices().items()}
    devs[i].update(seen=int(time.time()), ip=ip)
    try:
        save_devices(devs)
    except web.HTTPException:              # only "last used" is lost: sign in anyway
        pass
    resp = web.Response(status=303, headers={"Location": nxt, "Cache-Control": "no-store"})
    set_session_cookie(resp, request, i, d["key"], REMEMBER_SECONDS, True, scope="device")
    log.info("%s (a paired device) signed in from %s", d["name"], ip)
    return resp


async def auth_device_forget(request):
    """DELETE /auth/device (the app, its key in the Authorization header): the device forgot this arcade, or paired
    again, so its old entry goes from the Devices page. Only the key's holder can do this."""
    i, d = device_by_key(bearer(request))
    if d:
        devs = {k: dict(v) for k, v in load_devices().items()}
        devs.pop(i, None)
        save_devices(devs)
        for code in [c for c, v in _pad_codes.items() if v.get("device") == i]:
            del _pad_codes[code]
        log.info("%s unpaired itself", d["name"])
    return web.json_response({"ok": True})


def devices_list():
    devs = sorted(load_devices().items(), key=lambda kv: kv[1].get("paired") or 0)
    return [{"id": i, "name": d["name"], "model": d.get("model") or "", "role": d["role"], "paired": d.get("paired"),
             "seen": d.get("seen"), "ip": d.get("ip")} for i, d in devs]


def waiting_list():
    now = time.time()
    return [{"handle": v["handle"], "name": v["name"], "model": v["model"], "ip": v["ip"],
             "asked": int(v["asked"]), "left": int(v["expires"] - now)}
            for v in sorted(pairing_waiting(), key=lambda v: v["asked"])]


def devices_answer(**extra):
    return web.json_response({"devices": devices_list(), "waiting": waiting_list(), **extra},
                             headers={"Cache-Control": "no-store"})


async def devices_get(request):
    pairing_prune()
    _, acct = session_account(request)
    return devices_answer(you=acct.get("device"))


async def devices_pair(request):
    """POST {pin, name?}: pair the device that shows this code (as a regular user)."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    try:
        data = await request.json()
        pin, name = str(data.get("pin") or "").strip(), devices.clean_name(data.get("name"))
    except (ValueError, TypeError, AttributeError):
        return user_error("Bad request.")
    if not re.fullmatch(r"\d{4}", pin):
        return user_error("The code is 4 digits.")
    pairing_prune()
    v = next((v for v in pairing_waiting() if hmac.compare_digest(v["pin"], pin)), None)
    if not v:
        return user_error(f"No device is waiting with the code {pin}. Check the code on its screen: "
                          f"each code works for {PAIR_SECONDS // 60} minutes.", 404)
    devs = {k: dict(d) for k, d in load_devices().items()}
    i, key, now = devices.new_id(devs), devices.new_key(), int(time.time())
    name = name or v["name"]
    devs[i] = {"name": name, "model": v["model"], "role": "user", "key": devices.key_hash(key), "paired": now,
               "seen": None, "ip": v["ip"]}
    save_devices(devs)
    v.update(status="paired", id=i, key=key, name=name, expires=time.time() + 60)
    log.info("%s paired %s (%s) as a regular user", you, name, v["ip"])
    return devices_answer(paired={"id": i, "name": name})


async def devices_refuse(request):
    """POST {handle}: turn down a device that is waiting to pair (it shows "turned down")."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    try:
        handle = str((await request.json()).get("handle") or "")
    except (ValueError, TypeError, AttributeError):
        return user_error("Bad request.")
    v = next((v for v in pairing_waiting() if v["handle"] == handle), None)
    if v:
        v.update(status="refused", expires=time.time() + 60)
        log.info("%s turned down %s (%s)", you, v["name"], v["ip"])
    return devices_answer()


async def devices_change(request):
    """PUT {name} and / or {role} of a paired device."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, acct = session_account(request)
    i = request.match_info["id"]
    try:
        data = await request.json()
        name, role = data.get("name"), data.get("role")
    except (ValueError, TypeError, AttributeError):
        return user_error("Bad request.")
    devs = {k: dict(d) for k, d in load_devices().items()}
    if i not in devs:
        return user_error("That device is no longer paired.", 404)
    if role is not None:
        if role not in devices.ROLES:
            return user_error("Unknown role.")
        if i == acct.get("device") and role != devs[i]["role"]:
            return user_error("A device can't change its own role: do it from another device or account.")
        if role != devs[i]["role"]:
            log.info("%s made the device %s %s", you, devs[i]["name"], "an administrator" if role == "admin" else "a regular user")
        devs[i]["role"] = role
    if name is not None:
        name = devices.clean_name(name)
        if not name:
            return user_error("Give the device a name.")
        devs[i]["name"] = name
    save_devices(devs)
    return devices_answer()


async def devices_delete(request):
    """DELETE: unpair a device. It is signed out at once, and so are the phones it signed in."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, acct = session_account(request)
    i = request.match_info["id"]
    if i == acct.get("device"):
        return user_error("A device can't unpair itself here: do it from another device or account.")
    devs = {k: dict(d) for k, d in load_devices().items()}
    if i not in devs:
        return user_error("That device is no longer paired.", 404)
    gone = devs.pop(i)
    save_devices(devs)
    for code in [c for c, v in _pad_codes.items() if v.get("device") == i]:
        del _pad_codes[code]
    log.info("%s unpaired %s", you, gone["name"])
    return devices_answer()


# ---- Appearance: the panel's name, logo, tab icon and accent colour, set by administrators on
# www/appearance.html. Read under /auth/ (no sign-in needed), because the sign-in page shows them too.
WWW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")
APPEARANCE_DIR = os.path.join(STATE_DIR, "appearance")
APPEARANCE_FILE = os.path.join(APPEARANCE_DIR, "appearance.json")
APPEARANCE_DEFAULT = {"name": "Arcade", "accent": "#e2483d", "logo": None, "icon": None, "v": 0}
IMAGE_LIMIT = {"logo": 1024 * 1024, "icon": 256 * 1024}
IMAGE_TYPES = (                         # recognised by their first bytes, whatever the browser claims
    (lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"), "image/png", "png"),
    (lambda b: b.startswith(b"\xff\xd8\xff"), "image/jpeg", "jpg"),
    (lambda b: b[:6] in (b"GIF87a", b"GIF89a"), "image/gif", "gif"),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP", "image/webp", "webp"),
    (lambda b: b[:4] == b"\x00\x00\x01\x00", "image/x-icon", "ico"),
    (lambda b: b.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<") and b"<svg" in b[:4096].lower(), "image/svg+xml", "svg"),
)
# an uploaded SVG could carry a script: forbid scripts even when someone opens the image on its own
IMAGE_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
                 "X-Content-Type-Options": "nosniff"}


def default_icon(accent):
    """The built-in joystick, in the accent colour."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 34 34">'
            f'<rect x="1" y="1" width="32" height="32" rx="9" fill="#1d2129" stroke="#343b48"/>'
            f'<rect x="9" y="22" width="16" height="5" rx="2.5" fill="#3a404b"/>'
            f'<rect x="15.5" y="12" width="3" height="11" rx="1.5" fill="#9aa2b0"/>'
            f'<circle cx="17" cy="11" r="5" fill="{accent}"/>'
            f'<circle cx="15.4" cy="9.4" r="1.6" fill="rgba(255,255,255,.4)"/></svg>').encode()


def load_appearance():
    try:
        with open(APPEARANCE_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    a = dict(APPEARANCE_DEFAULT)
    a.update({k: data[k] for k in APPEARANCE_DEFAULT if k in data})
    return a


def save_appearance(a):
    os.makedirs(APPEARANCE_DIR, mode=0o755, exist_ok=True)
    a["v"] = int(a.get("v") or 0) + 1            # new image URLs, so browsers drop their cached copies
    tmp = APPEARANCE_FILE + ".new"
    with open(tmp, "w") as f:
        json.dump(a, f)
    os.replace(tmp, APPEARANCE_FILE)


def appearance_public(a):
    v = a["v"]
    return {"name": a["name"], "accent": a["accent"], "v": v,
            "logo": f"/auth/appearance/logo?v={v}" if a["logo"] else None,
            "icon": f"/auth/appearance/icon?v={v}", "customIcon": bool(a["icon"])}


async def appearance_get(request):
    return web.json_response(appearance_public(load_appearance()), headers={"Cache-Control": "no-cache"})


_arcade_id = None


def arcade_id():
    """A stable id for this arcade, so the app (android/) knows it again when its address changes: from the
    machine id, hashed (it says nothing about the machine)."""
    global _arcade_id
    if _arcade_id is None:
        seed = ""
        for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                with open(path) as f:
                    seed = f.read().strip()
            except OSError:
                continue
            if seed:
                break
        _arcade_id = hashlib.sha256(("retropie-web " + (seed or socket.gethostname())).encode()).hexdigest()[:16]
    return _arcade_id


async def auth_hello(request):
    """For the app, which finds arcades on the network (Avahi, /etc/avahi/services/retropie-web.service): that this
    address is a RetroPie-Web panel, which arcade it is, its version and how it looks. No sign-in, like the
    appearance. "pairing": devices can pair (see Devices); with a device's key in the Authorization header, also
    "device": {"paired": true, "id", "name", "role"}, or {"paired": false} when the arcade does not know the key."""
    out = {"app": "retropie-web", "api": 1, "id": arcade_id(), "version": update.installed(), "pairing": True,
           **appearance_public(load_appearance())}
    key = bearer(request)
    if key:
        i, d = device_by_key(key)
        out["device"] = {"paired": True, "id": i, "name": d["name"], "role": d["role"]} if d else {"paired": False}
    return web.json_response(out, headers={"Cache-Control": "no-store"})


async def appearance_js(request):
    return web.FileResponse(os.path.join(WWW_DIR, "appearance.js"), headers={"Cache-Control": "no-cache"})


async def tv_js(request):
    """The TV remote's navigation (www/tv.js), for every page: the sign-in page too, so under /auth/."""
    return web.FileResponse(os.path.join(WWW_DIR, "tv.js"), headers={"Cache-Control": "no-cache"})


async def appearance_image(request):
    """The logo, or the tab icon: the uploaded one, else the logo, else the built-in joystick."""
    which = request.match_info["which"]
    a = load_appearance()
    item = a[which] or (a["logo"] if which == "icon" else None)
    headers = dict(IMAGE_HEADERS, **{"Cache-Control": "public, max-age=31536000, immutable"
                                     if "v" in request.query else "no-cache"})
    if item:
        try:
            with open(os.path.join(APPEARANCE_DIR, item["file"]), "rb") as f:
                return web.Response(body=f.read(), content_type=item["type"], headers=headers)
        except OSError:
            pass
    if which == "icon":
        return web.Response(body=default_icon(a["accent"]), content_type="image/svg+xml", headers=headers)
    raise web.HTTPNotFound()


async def appearance_set(request):
    """{name} and / or {accent} (administrators)."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise TypeError
    except (ValueError, TypeError):
        return user_error("Bad request.")
    a = load_appearance()
    if "name" in data:
        name = " ".join(str(data["name"]).split())
        if not 1 <= len(name) <= 40:
            return user_error("Use a name of 1 to 40 characters.")
        a["name"] = name
    if "accent" in data:
        accent = str(data["accent"]).strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", accent):
            return user_error("Pick a colour like #e2483d.")
        a["accent"] = accent
    save_appearance(a)
    log.info("%s set the panel's name to %r and its colour to %s", you, a["name"], a["accent"])
    return web.json_response(appearance_public(a))


async def appearance_upload(request):
    """The image itself as the request body (administrators)."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    which, limit = request.match_info["which"], IMAGE_LIMIT[request.match_info["which"]]
    body = b""
    if (request.content_length or 0) <= limit:
        while len(body) <= limit:            # one read() may return only part of what was sent
            chunk = await request.content.read(limit + 1 - len(body))
            if not chunk:
                break
            body += chunk
    if (request.content_length or 0) > limit or len(body) > limit:
        return user_error(f"That image is too big: at most {limit // 1024} KB.", 413)
    kind = next(((ctype, ext) for test, ctype, ext in IMAGE_TYPES if test(body)), None)
    if not kind:
        return user_error("Use a PNG, JPEG, GIF, WebP, SVG or ICO image.")
    a = load_appearance()
    os.makedirs(APPEARANCE_DIR, mode=0o755, exist_ok=True)
    name = f"{which}.{kind[1]}"
    tmp = os.path.join(APPEARANCE_DIR, name + ".new")
    with open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, os.path.join(APPEARANCE_DIR, name))
    old = a[which]
    if old and old["file"] != name:
        try:
            os.remove(os.path.join(APPEARANCE_DIR, old["file"]))
        except OSError:
            pass
    a[which] = {"file": name, "type": kind[0]}
    save_appearance(a)
    log.info("%s uploaded a new %s (%s, %d bytes)", you, which, kind[1], len(body))
    return web.json_response(appearance_public(a))


async def appearance_remove(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    you, _ = session_account(request)
    which = request.match_info["which"]
    a = load_appearance()
    if a[which]:
        try:
            os.remove(os.path.join(APPEARANCE_DIR, a[which]["file"]))
        except OSError:
            pass
        a[which] = None
        save_appearance(a)
        log.info("%s removed the %s", you, which)
    return web.json_response(appearance_public(a))


@web.middleware
async def require_session(request, handler):
    """The same checks for this service's own endpoints, in case anything reaches it around Caddy."""
    if request.path.startswith(("/api/", "/ws")):
        user, acct = session_account(request)
        if not acct or acct["change"]:
            return web.Response(status=401, text="sign in first")
        if acct["role"] != "admin" and is_admin_path(request.path):
            return web.Response(status=403, text="administrators only")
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
                # the Controls page: "probe" asks for a confirmation of where the press went; "dry" only asks,
                # nothing is pressed on the arcade
                if data.get("dry") and kind in ("btn", "axis", "stick"):
                    await ws.send_str(json.dumps(probe_reply(data, data.get("t"), player)))
                    continue
                if kind == "btn":
                    route_button(str(data.get("b")), int(data.get("d")) == 1, player)
                elif kind == "axis":
                    route_axis(str(data.get("a")), int(data.get("v")), player)
                elif kind == "stick":
                    stick, x, y = int(data.get("s")), int(data.get("x")), int(data.get("y"))
                    if stick in (0, 1):
                        route_stick(stick, max(-32767, min(32767, x)), max(-32767, min(32767, y)), player)
                elif kind == "cmd":
                    c = str(data.get("c"))
                    if c == "QUIT" and ra.running:
                        busy_steps(*quitting_steps())
                    ra.command(c)
                elif kind == "player":
                    p = int(data.get("p"))
                    if p in (0, 1, 2) and p != ra.player:
                        ra.release_all()
                        pad.release_all()
                        ra.player = p
                        log.info("web pad now drives %s", f"player {p}" if p else "an extra player")
                        await broadcast_state()
                if "probe" in data and kind in ("btn", "axis", "stick"):
                    await ws.send_str(json.dumps(probe_reply(data, kind, player)))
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


async def as_user(*cmd):
    """Run a command in the RetroPie user's session (its sound server) and return (rc, stdout)."""
    uid = pwd.getpwnam(ARCADE_USER).pw_uid
    try:
        proc = await asyncio.create_subprocess_exec(
            "runuser", "-u", ARCADE_USER, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{uid}", "LC_ALL=C", *cmd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
    except (OSError, asyncio.TimeoutError):
        return 1, ""
    return proc.returncode, out.decode(errors="replace").strip()


AMIXER_CONTROLS = ("Master", "PCM", "Headphone", "HDMI", "Speaker", "Digital")


class Speakers:
    """The machine's own speakers. Works with PipeWire (wpctl), PulseAudio (pactl, the official RetroPie image
    with PulseAudio) or plain ALSA (amixer); the first one that answers is used."""

    def __init__(self):
        self.kind = None
        self.control = None                # amixer: the mixer control used

    async def _detect(self):
        if shutil.which("wpctl") and (await as_user("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"))[0] == 0:
            return "wpctl"
        if shutil.which("pactl") and (await as_user("pactl", "info"))[0] == 0:
            return "pactl"
        if shutil.which("amixer"):
            rc, out = await as_user("amixer", "scontrols")
            names = re.findall(r"Simple mixer control '([^']+)'", out)
            self.control = next((c for c in AMIXER_CONTROLS if c in names), names[0] if names else None)
            if rc == 0 and self.control:
                return "amixer"
        return None

    async def state(self):
        """{"muted", "volume" (0..1)}, or None when no sound system answers."""
        for attempt in (0, 1):
            if not self.kind:
                self.kind = await self._detect()
                if not self.kind:
                    return None
            st = await getattr(self, "_state_" + self.kind)()
            if st is not None:
                return st
            self.kind = None               # the sound system changed (or restarted): look again once
        return None

    async def set(self, volume=None, muted=None):
        if not self.kind and not await self.state():
            return False
        return await getattr(self, "_set_" + self.kind)(volume, muted)

    async def _state_wpctl(self):
        rc, out = await as_user("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")   # "Volume: 1.00 [MUTED]"
        m = re.search(r"Volume:\s*([0-9.]+)", out)
        return {"muted": "[MUTED]" in out, "volume": float(m.group(1))} if rc == 0 and m else None

    async def _set_wpctl(self, volume, muted):
        rc = 0
        if volume is not None:
            rc, _ = await as_user("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{volume:.2f}")
        if muted is not None and rc == 0:
            rc, _ = await as_user("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0")
        return rc == 0

    async def _state_pactl(self):
        rc, info = await as_user("pactl", "info")
        m = re.search(r"^Default Sink: (.+)$", info, re.M)
        if rc != 0 or not m:
            return None
        rc, sinks = await as_user("pactl", "list", "sinks")
        for block in sinks.split("Sink #")[1:]:
            if re.search(r"^\s*Name: " + re.escape(m.group(1)) + r"$", block, re.M):
                vol = re.search(r"^\s*Volume:.*?(\d+)%", block, re.M)
                mute = re.search(r"^\s*Mute: (\w+)", block, re.M)
                return {"muted": bool(mute) and mute.group(1) == "yes",
                        "volume": int(vol.group(1)) / 100 if vol else None}
        return None

    async def _set_pactl(self, volume, muted):
        rc = 0
        if volume is not None:
            rc, _ = await as_user("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{round(volume * 100)}%")
        if muted is not None and rc == 0:
            rc, _ = await as_user("pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0")
        return rc == 0

    async def _state_amixer(self):
        rc, out = await as_user("amixer", "-M", "get", self.control)
        vol = re.search(r"\[(\d+)%\]", out)
        if rc != 0 or not vol:
            return None
        return {"muted": "[off]" in out, "volume": int(vol.group(1)) / 100}

    async def _set_amixer(self, volume, muted):
        rc = 0
        if volume is not None:
            rc, _ = await as_user("amixer", "-q", "-M", "set", self.control, f"{round(volume * 100)}%")
        if muted is not None and rc == 0:
            rc, _ = await as_user("amixer", "-q", "set", self.control, "mute" if muted else "unmute")
        return rc == 0


speakers = Speakers()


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
MAX_MJPEG_VIEWERS = 2
mjpeg_viewers = 0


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
    state = await speakers.state()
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
    ok = await speakers.set(volume, muted)
    state = await speakers.state()
    if not ok or state is None:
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
# Button combinations (two cabinet buttons together = one RetroPad button; RetroArch cannot bind that itself).
# combos.json: {platform: {player: {function: {"keys": [first, second], "slot": n}}}}, a key being a taught input
# ({"dev", "ra"}); the first key is the one held first (it waits for its partner, see Chords). Each combination
# presses extra button `slot` of the panel's copy of that encoder, and the platform's RetroArch config binds the
# function to that button's number (input_playerN_<function>_btn), so it is an ordinary RetroArch setting.
COMBOS_FILE = os.path.join(STATE_DIR, "combos.json")
COMBO_SLOTS = 8
COMBO_CODES = [0x2c0 + i for i in range(COMBO_SLOTS)]        # BTN_TRIGGER_HAPPY1..8: buttons only the copies have
COMBO_FUNCS = tuple(f for f in RA_FUNCS if f not in ("up", "down", "left", "right"))


def load_combos():
    try:
        with open(COMBOS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def combo_index(keys, slot):
    """RetroArch's number for extra button `slot` on the copy of a device with these key codes."""
    return ra_button_numbers(set(keys) | set(COMBO_CODES))[COMBO_CODES[slot]]


def joypad_driver():
    """RetroArch's joypad driver as RetroPie's main config sets it ("udev" when unset: RetroPie's default)."""
    return ra_read(os.path.join(CONFIGS, "all", "retroarch.cfg")).get("input_joypad_driver") or "udev"


# RetroPie's launcher runs these scripts (as the RetroPie user, with the platform as $1) just before the emulator
# starts and after it ends: the copies must be in place before RetroArch looks for controllers. One line each,
# added next to whatever the scripts already hold; uninstalling the panel removes the lines with this mark.
HOOK_MARK = "# arcade-panel: button combinations"
HOOKS = {"runcommand-onstart.sh": "start", "runcommand-onend.sh": "end"}


def ensure_hooks():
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


def ra_button_numbers(keys):
    """RetroArch's numbers (udev driver) for a device's buttons: {key code: number}."""
    KEY_UP, KEY_DOWN, BTN_MISC, KEY_MAX = 103, 108, 0x100, 0x2ff
    ra, n = {}, 0                         # udev_joypad.c: KEY_UP..KEY_DOWN, BTN_MISC.., 0.., KEY_DOWN+1..
    for rng in (range(KEY_UP, KEY_DOWN + 1), range(BTN_MISC, KEY_MAX), range(0, KEY_UP), range(KEY_DOWN + 1, BTN_MISC)):
        for c in rng:
            if c in keys and n < 64:
                ra[c] = n
                n += 1
    return ra


def input_indices(dev):
    """How RetroArch (udev driver) and SDL (EmulationStation) number this device's buttons and axes."""
    caps = dev.capabilities(absinfo=True)
    keys = set(caps.get(e.EV_KEY, []))
    BTN_JOYSTICK, KEY_MAX = 0x120, 0x2ff
    ra = ra_button_numbers(keys)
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
                          "buttons": len([k for k in keys if k >= 0x100]), "keys": sorted(keys)})
        finally:
            dev.close()
    found.sort(key=lambda d: d["syspath"])
    for port, d in enumerate(found):
        d["port"] = port
    return found


class Listener:
    """Streams presses on the cabinet's controls to the setup pages. Several pages can listen at once (two
    administrators, or one page open on two devices): the controls are read once and every page gets every
    press. While at least one page teaches or assigns, the encoders are grabbed, so the presses do not also
    drive EmulationStation; while pages only show the presses (their layout step) the encoders are just
    watched and the arcade keeps working normally. When the last page leaves, the arcade has them back."""

    class Sub:
        """One listening page."""
        def __init__(self, grab):
            self.id, self.grab, self.active = secrets.token_hex(8), grab, True
            self.queue = asyncio.Queue(maxsize=200)

    def __init__(self):
        self.devices, self.tasks, self.subs, self.grabbed, self._lock = [], [], {}, False, None

    def grabbing(self):
        return sum(1 for s in self.subs.values() if s.grab)

    async def subscribe(self, grab=True):
        sub = self.Sub(grab)
        self.subs[sub.id] = sub
        await self._update()
        return sub

    async def unsubscribe(self, sub_id):
        sub = self.subs.pop(sub_id, None)
        if sub:
            sub.active = False
            await self._update()

    async def stop(self):
        """A game starts: every page stops listening and the encoders go back to RetroArch at once."""
        for sub in self.subs.values():
            sub.active = False
        self.subs.clear()
        await self._update()

    async def _update(self):
        if self._lock is None:
            self._lock = asyncio.Lock()          # made inside the running loop (Python 3.7 binds it there)
        async with self._lock:
            want_grab = self.grabbing() > 0
            if not self.subs:
                self._close()
            elif not self.devices:
                self._open(want_grab)
            elif want_grab != self.grabbed:
                for dev in self.devices:
                    try:
                        if want_grab:
                            dev.grab()
                        else:
                            dev.ungrab()
                    except OSError as ex:
                        log.warning("cannot %s %s: %s", "grab" if want_grab else "release", dev.path, ex)
                self.grabbed = want_grab
                log.info("%s the controllers for the setup page", "took over" if want_grab else "gave back")
            # every page learns how many pages hold the controllers, so each can say whether others do too
            for sub in self.subs.values():
                if not sub.queue.full():
                    sub.queue.put_nowait({"kind": "pages", "grab": self.grabbing()})

    def _open(self, grab):
        for info in joysticks():
            if info["virtual"]:
                continue
            try:
                dev = InputDevice(info["path"])
                if grab:
                    dev.grab()
            except OSError as ex:
                log.warning("cannot listen to %s: %s", info["path"], ex)
                continue
            self.devices.append(dev)
            self.tasks.append(asyncio.ensure_future(self._read(dev, info)))
        self.grabbed = grab
        log.info("%s %d controller(s) for the setup page", "listening to" if grab else "watching (not taking over)", len(self.devices))

    def _close(self):
        for t in self.tasks:
            t.cancel()
        for dev in self.devices:
            if self.grabbed:
                try:
                    dev.ungrab()
                except OSError:
                    pass
            dev.close()
        if self.devices:
            log.info("stopped listening to the controllers")
        self.devices, self.tasks, self.grabbed = [], [], False

    def _put(self, msg):
        for sub in list(self.subs.values()):
            if not sub.queue.full():
                sub.queue.put_nowait(msg)

    async def _read(self, dev, info):
        ra_btn, sdl_btn, axes = input_indices(dev)
        base = {"dev": info["dev"], "name": info["name"], "port": info["port"]}
        state, pos = {}, {}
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
                    v = max(-1.0, min(1.0, (ev.value - (a["min"] + half)) / half))
                    # the exact position, so the drawing can move the stick's ball with it (tiny jitter skipped)
                    shown = round(v, 2) if abs(v) >= 0.02 else 0.0
                    if pos.get(ev.code) != shown and (abs(shown - pos.get(ev.code, 9)) >= 0.02 or shown in (0.0, 1.0, -1.0)):
                        pos[ev.code] = shown
                        self._put({**base, "kind": "pos", "sdl": a["sdl"], "v": shown})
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


HOLD_ALONE = 0.5          # a combination's first button held alone this long goes to the game as itself
TAP = 0.04                # a short press stays down this long on the copy, so RetroArch sees it in a frame
TAKEOVER_FILE = os.path.join(STATE_DIR, "takeover.json")    # encoders hidden from RetroArch, to put back after a crash


class Chords:
    """One encoder's buttons on their way to its copy. Everything passes straight through, except a combination's
    first button: it waits until its partner comes (then only the combination's extra button is pressed), it is
    let go (then it goes out as a short press), or HOLD_ALONE passes (then it goes out as held; a partner that comes
    later still makes the combination, after taking that button back). Any other button pressed while it waits
    sends it first, so RetroArch's hotkeys (Hotkey + Start...) work as before."""

    def __init__(self, ui, pairs):           # pairs: [(first code, second code, extra code)]
        self.ui, self.pairs = ui, {}
        for first, second, extra in pairs:
            self.pairs.setdefault(first, {})[second] = extra
        self.firsts = {}                      # a first button held: "wait" | "sent" | "used"
        self.timers = {}                      # first button -> its HOLD_ALONE timer
        self.taps = {}                        # first button -> the end of its short press
        self.on = {}                          # second button -> (its first, extra) held as a combination
        self.mute = set()                     # buttons whose release the game must not see
        self.down = set()                     # codes held on the copy
        self.dirty = False

    def _out(self, code, value):
        self.ui.write(e.EV_KEY, code, value)
        (self.down.add if value else self.down.discard)(code)
        self.dirty = True

    def _flush(self):
        if self.dirty:
            self.ui.syn()
            self.dirty = False

    def batch(self, events):
        """One report of the encoder (its events up to SYN_REPORT)."""
        for ev in events:
            if ev.type not in (e.EV_KEY, e.EV_MSC):
                self.ui.write(ev.type, ev.code, ev.value)
                self.dirty = True
        # buttons that went down in the same report: a combination's first button first, whatever the codes' order
        for ev in sorted((ev for ev in events if ev.type == e.EV_KEY),
                         key=lambda ev: 0 if ev.value == 1 and ev.code in self.pairs else 1):
            self.key(ev.code, ev.value)
        self._flush()

    def key(self, code, value):
        if value == 2:                        # autorepeat
            return
        if value:
            for first, state in self.firsts.items():
                extra = self.pairs[first].get(code)
                if extra is not None:         # its partner: the combination
                    if state == "sent":
                        self._out(first, 0)   # the game had the first button alone: take it back
                    self._cancel(first)
                    self.firsts[first] = "used"
                    self.on[code] = (first, extra)
                    self._out(extra, 1)
                    return
            if code in self.pairs:
                self.firsts[code] = "wait"
                self.timers[code] = asyncio.get_running_loop().call_later(HOLD_ALONE, self._alone, code)
                return
            for first, state in self.firsts.items():
                if state == "wait":           # not its partner: the waiting button goes first
                    self._cancel(first)
                    self.firsts[first] = "sent"
                    self._out(first, 1)
            self._out(code, 1)
            return
        if code in self.on:
            self._out(self.on.pop(code)[1], 0)
            return
        if code in self.firsts:
            state = self.firsts.pop(code)
            self._cancel(code)
            for second, (first, extra) in list(self.on.items()):
                if first == code:             # the combination ends with its first button
                    del self.on[second]
                    self._out(extra, 0)
                    self.mute.add(second)
            if state == "wait":               # pressed and let go alone: a short press
                if code in self.down:         # the last short press is still down: end it first
                    self._cancel_tap(code)
                    self._out(code, 0)
                    self._flush()
                self._out(code, 1)
                self._flush()
                self.taps[code] = asyncio.get_running_loop().call_later(TAP, self._release, code)
            elif state == "sent":
                self._out(code, 0)
            return
        if code in self.mute:
            self.mute.discard(code)
            return
        self._out(code, 0)

    def _cancel(self, code):
        t = self.timers.pop(code, None)
        if t:
            t.cancel()

    def _alone(self, code):
        self.timers.pop(code, None)
        if self.firsts.get(code) == "wait":
            self.firsts[code] = "sent"
            self._out(code, 1)
            self._flush()

    def _cancel_tap(self, code):
        t = self.taps.pop(code, None)
        if t:
            t.cancel()

    def _release(self, code):
        self.taps.pop(code, None)
        if code in self.down and code not in self.firsts:   # (pressed again meanwhile: that press decides)
            self._out(code, 0)
            self._flush()

    def release_all(self):
        for t in list(self.timers.values()) + list(self.taps.values()):
            t.cancel()
        self.timers.clear()
        self.taps.clear()
        for code in list(self.down):
            self._out(code, 0)
        self._flush()


def _takeover_state():
    try:
        with open(TAKEOVER_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _unhide():
    """Give every encoder hidden for a combination game its permissions back (also after a crash)."""
    state = _takeover_state()
    for h in (state or {}).get("hidden", []):
        try:
            os.chmod(h["path"], h["mode"])
        except (OSError, KeyError, TypeError):
            pass
    try:
        os.remove(TAKEOVER_FILE)
    except OSError:
        pass


class Takeover:
    """Button combinations in games of a platform that has some (see combos.json). RetroPie's launch hook calls
    start() just before RetroArch starts: the panel makes a copy of every joystick (same name and ids, so all
    RetroArch and EmulationStation settings apply, plus COMBO_SLOTS extra buttons), lets only root open the real
    ones for this game, so RetroArch finds the copies in their places (it takes the lowest free slot, in sysfs
    order), grabs the real ones and passes their presses on through Chords. stop() undoes it all when the game ends.
    Without the panel or the hook, RetroArch just gets the real encoders: only the combinations are missing."""

    def __init__(self):
        self.system, self.devs, self._lock = None, [], None

    async def start(self, system):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            await self._stop()
            if await run_blocking(_takeover_state):   # left from a crash: their real permissions first
                await run_blocking(_unhide)
            combos = load_combos().get(system) or {}
            if not any(combos.values()) or joypad_driver() != "udev":
                return False
            await listener.stop()             # a setup page may be holding the encoders
            pad.suppress(True)                # the web pad would take a copy's slot in RetroArch
            try:
                self.devs = await run_blocking(self._take, system, combos)
            except Exception:
                log.exception("button combinations: taking over the controllers failed")
                self.devs = []
            if not self.devs:
                await run_blocking(_unhide)
                pad.suppress(False)
                return False
            for o in self.devs:
                o["chords"] = Chords(o["ui"], o["pairs"])
                o["task"] = asyncio.ensure_future(self._pump(o))
            self.system = system
            log.info("button combinations on for %s: %d controller(s) passed through copies, %d combination(s)",
                     system, len(self.devs), sum(len(o["pairs"]) for o in self.devs))
            return True

    def _take(self, system, combos):
        infos = [j for j in joysticks() if not j["virtual"]]
        if not infos:
            return []
        by_dev = {}
        for fns in combos.values():
            for c in fns.values():
                by_dev.setdefault(c["keys"][0]["dev"], []).append(c)
        opened = []
        try:
            for info in infos:
                dev = InputDevice(info["path"])
                opened.append({"info": info, "dev": dev})
                caps = dev.capabilities(absinfo=True)
                caps.pop(e.EV_SYN, None)
                caps.pop(e.EV_FF, None)
                keys = set(caps.get(e.EV_KEY, []))
                caps[e.EV_KEY] = sorted(keys | set(COMBO_CODES))
                code_of = {n: c for c, n in ra_button_numbers(keys).items()}
                pairs = []
                for c in by_dev.get(info["dev"], []):
                    first, second = (code_of.get(k["ra"]) for k in c["keys"])
                    if first is not None and second is not None:
                        pairs.append((first, second, COMBO_CODES[c["slot"]]))
                opened[-1].update(caps=caps, pairs=pairs)
            # the copies, in the order RetroArch is to number them: it goes by sysfs path, and a copy made later
            # can sort first ("input100" before "input99"); then all are made again, with numbers of one length
            for _ in range(3):
                for o in opened:
                    d = o["dev"]
                    o["ui"] = UInput(o["caps"], name=d.name, vendor=d.info.vendor, product=d.info.product,
                                     version=d.info.version, bustype=d.info.bustype, phys="arcade-panel-copy")
                paths = [os.path.realpath("/sys/class/input/" + os.path.basename(o["ui"].device.path))
                         if getattr(o["ui"], "device", None) else "" for o in opened]
                if paths == sorted(paths):
                    break
                for o in opened:
                    o["ui"].close()
                    o["ui"] = None
            else:
                raise OSError("the copies would not come in the encoders' order")
            hidden = [{"path": o["info"]["path"], "mode": os.stat(o["info"]["path"]).st_mode & 0o7777} for o in opened]
            with open(TAKEOVER_FILE, "w") as f:   # first, so a crash in between still puts them back
                json.dump({"system": system, "hidden": hidden}, f)
            for o, h in zip(opened, hidden):
                os.chmod(h["path"], h["mode"] & ~0o066)
                o["dev"].grab()
            return opened
        except Exception:
            for o in opened:
                for close in (lambda: o["dev"].ungrab(), lambda: o["dev"].close(),
                              lambda: o["ui"].close() if o.get("ui") else None):
                    try:
                        close()
                    except OSError:
                        pass
            raise

    async def _pump(self, o):
        batch = []
        try:
            async for ev in o["dev"].async_read_loop():
                if ev.type == e.EV_SYN:
                    if ev.code == e.SYN_REPORT:
                        o["chords"].batch(batch)
                        batch = []
                    continue
                batch.append(ev)
        except (OSError, asyncio.CancelledError):
            pass

    async def stop(self):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            await self._stop()

    async def _stop(self):
        if not self.devs:
            return
        for o in self.devs:
            o["task"].cancel()
            o["chords"].release_all()
        for o in self.devs:
            for close in (o["dev"].ungrab, o["dev"].close):
                try:
                    close()
                except OSError:
                    pass
        await run_blocking(_unhide)
        for o in self.devs:
            o["ui"].close()
        log.info("button combinations off: the controllers are RetroArch's own again")
        self.devs, self.system = [], None
        pad.suppress(False)

    async def recover(self):
        """At start: a combination game that runs on (the panel was restarted) gets its copies again, in the
        slots the old ones left; anything else gets its encoders back."""
        state = await run_blocking(_takeover_state)
        if not state:
            return
        info = read_game_info()
        await run_blocking(_unhide)
        if await run_blocking(RetroArch.game_running) and info["system"] == state.get("system"):
            log.info("button combinations: a %s game runs on, taking over its controllers again", info["system"])
            await self.start(info["system"])


takeover = Takeover()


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
            "profiles": profiles(), "systems": systems(), "backups": backups[:5],
            "combos": load_combos(), "combo_slots": COMBO_SLOTS, "joypad_driver": joypad_driver()}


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
    """Server-sent events: one message per press/release on the cabinet's controls. Several pages may listen
    at once; each gets every press, and none takes the controls away from another."""
    if ra.running or takeover.devs:           # (a combination game holds them from just before it starts)
        return web.Response(status=409, text="a game is running")
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                       "X-Accel-Buffering": "no"})
    await resp.prepare(request)
    grab = request.query.get("grab", "1") != "0"         # ?grab=0: only show presses, the arcade keeps them
    sub = await listener.subscribe(grab)
    last_press = time.monotonic()
    try:
        ready = {"devices": len(listener.devices), "id": sub.id}   # the id lets the page release only itself
        await resp.write(f"event: ready\ndata: {json.dumps(ready)}\n\n".encode())
        while sub.active and not ra.running:
            if request.transport is None or request.transport.is_closing():
                break                                      # the page is gone: give the cabinet back
            try:
                msg = await asyncio.wait_for(sub.queue.get(), timeout=1)
                await resp.write(f"data: {json.dumps(msg)}\n\n".encode())
                if msg.get("kind") != "pages":
                    last_press = time.monotonic()
            except asyncio.TimeoutError:
                if grab and time.monotonic() - last_press > LISTEN_IDLE:
                    await resp.write(b"event: idle\ndata: {}\n\n")
                    break                                  # nobody is teaching: the cabinet works normally again
                if int(time.monotonic()) % 2 == 0:
                    await resp.write(b": .\n\n")         # lets the proxy notice a closed page quickly
    except (ConnectionResetError, RuntimeError, asyncio.CancelledError):
        pass
    finally:
        await listener.unsubscribe(sub.id)
    return resp


async def internal_game(request):
    """RetroPie's launch hooks (runcommand-onstart.sh / -onend.sh, see ensure_hooks): button combinations for the
    game about to start, or off when it ended. Only from the Pi itself: Caddy never forwards /internal, and a
    request that came through a proxy is refused anyway."""
    if request.headers.get("X-Forwarded-For") or request.remote not in ("127.0.0.1", "::1"):
        return web.Response(status=403, text="local only")
    if request.match_info["what"] == "start":
        system, emulator = request.query.get("system", ""), request.query.get("emulator", "")
        # only RetroArch's emulators read the extra buttons' settings; the others keep the encoders
        on = bool(SYSTEM_RE.match(system)) and emulator.startswith("lr-") and await takeover.start(system)
        return web.json_response({"ok": True, "combinations": on})
    await takeover.stop()
    return web.json_response({"ok": True})


async def cabinet_release(request):
    """A setup page left the teach/assign steps or closed: end its own listening now. Pages on other devices
    keep theirs, and the arcade gets its controls back once no page holds them."""
    await listener.unsubscribe(request.query.get("id", ""))
    return web.json_response({"ok": True})


def _combo_key(k):
    if not isinstance(k, dict) or not isinstance(k.get("dev"), str) or not 0 < len(k["dev"]) <= 200:
        raise ValueError("bad button in a combination")
    if not isinstance(k.get("ra"), int) or isinstance(k["ra"], bool) or not 0 <= k["ra"] < 64:
        raise ValueError("bad button in a combination")
    return {"dev": k["dev"], "ra": k["ra"]}


def _validate_combos(data, known):
    """{platform: {player: {function: [first, second] or None}}} -> the same, checked."""
    out = {}
    for sid, players in (data or {}).items():
        if sid not in known or not isinstance(players, dict):
            raise ValueError(f"unknown platform {sid!r}")
        for player, fns in players.items():
            if player not in ("1", "2", "3", "4") or not isinstance(fns, dict):
                raise ValueError(f"bad player {player!r}")
            for fn, keys in fns.items():
                if fn not in COMBO_FUNCS:
                    raise ValueError(f"{fn!r} cannot be a combination")
                if keys is not None:
                    if not isinstance(keys, list) or len(keys) != 2:
                        raise ValueError("a combination is two buttons")
                    keys = [_combo_key(k) for k in keys]
                    if keys[0]["dev"] != keys[1]["dev"] or keys[0]["ra"] == keys[1]["ra"]:
                        raise ValueError("a combination is two different buttons of one controller")
                out.setdefault(sid, {}).setdefault(player, {})[fn] = keys
    return out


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


def _merge_combos(current, changes):
    """The combinations with these changes, and the RetroArch settings they need: (combos, {platform: binds}).
    A changed combination keeps its extra button; a new one gets the first free one of that controller's copy."""
    combos = json.loads(json.dumps(current))
    devs = {j["dev"]: j for j in joysticks() if not j["virtual"]}
    binds = {}
    for sid, players in changes.items():
        for player, fns in players.items():
            for fn, keys in fns.items():
                mine = combos.setdefault(sid, {}).setdefault(player, {})
                old = mine.pop(fn, None)
                if keys is None:
                    continue
                dev = devs.get(keys[0]["dev"])
                if not dev:
                    raise ValueError("The controller of that combination is not plugged in.")
                if old and old["keys"][0]["dev"] == keys[0]["dev"]:
                    slot = old["slot"]
                else:
                    used = {c["slot"] for p in combos[sid].values() for c in p.values() if c["keys"][0]["dev"] == keys[0]["dev"]}
                    free = [s for s in range(COMBO_SLOTS) if s not in used]
                    if not free:
                        raise ValueError(f"A controller can have at most {COMBO_SLOTS} combinations per platform.")
                    slot = free[0]
                mine[fn] = {"keys": keys, "slot": slot}
                binds.setdefault(sid, {}).update({f"input_player{player}_{fn}_btn": str(combo_index(dev["keys"], slot)),
                                                  f"input_player{player}_{fn}_axis": "nul"})
    for sid in list(combos):
        for p in [p for p, fns in combos[sid].items() if not fns]:
            del combos[sid][p]
        if not combos[sid]:
            del combos[sid]
    return combos, binds


def _apply(data):
    es, profs, syss = es_configs(), profiles(), systems()
    es_ch, prof_ch, sys_ch = _validate_changes(data, es, profs, syss)
    combo_ch = _validate_combos(data.get("combos"), {s["id"] for s in syss})
    combos_new = None
    if combo_ch:
        if joypad_driver() != "udev":
            raise ValueError(f"Combinations need RetroArch's udev joypad driver; this RetroArch uses {joypad_driver()!r}.")
        combos_new, combo_binds = _merge_combos(load_combos(), combo_ch)
        for sid, binds in combo_binds.items():       # a combination's own setting wins over the page's
            sys_ch.setdefault(sid, {}).update(binds)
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
    if combos_new is not None and combos_new != load_combos():
        if not os.path.exists(COMBOS_FILE):            # so the backup (and Undo) has a "before"
            with open(COMBOS_FILE, "w") as f:
                f.write("{}\n")
        new[COMBOS_FILE] = (json.dumps(combos_new, indent=1, sort_keys=True) + "\n").encode()
    if not new:
        return {"ok": True, "changed": [], "es_changed": False}
    stamp = _backup(list(new))
    for path, content in new.items():
        write_like(path, content)
    changed = ["button combinations" if p == COMBOS_FILE else os.path.relpath(p, CONFIGS).replace(os.sep, "/") for p in new]
    log.info("cabinet controls saved (backup %s): %s", stamp, ", ".join(changed))
    hooks = None
    if combos_new:
        try:
            ensure_hooks()
        except OSError as ex:
            log.warning("cannot add the launch hooks for combinations: %s", ex)
            hooks = str(ex)
    return {"ok": True, "backup": stamp, "changed": changed, "es_changed": es_changed, "hooks_error": hooks}


async def cabinet_apply(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if await run_blocking(update.running):
        return web.json_response({"error": UPDATING}, status=409)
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
        if item["path"] != COMBOS_FILE and not os.path.realpath(item["path"]).startswith(os.path.realpath(CONFIGS) + os.sep):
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
    if await run_blocking(update.running):
        return web.json_response({"error": UPDATING}, status=409)
    if ra.running:
        return web.json_response({"error": "A game is running."}, status=409)
    pid = _es_pid()
    if not pid:
        return web.json_response({"error": "EmulationStation is not running."}, status=409)
    es_marker("es-restart")
    busy_steps(("Restarting EmulationStation…", after_change(es_on_screen), 60))
    os.kill(pid, signal.SIGTERM)
    log.info("restarting EmulationStation (pid %d) for new controller settings", pid)
    return web.json_response({"ok": True})


def es_marker(name):
    """The marker files RetroPie's loop around EmulationStation acts on when it ends, as ES's own Quit menu
    writes them: es-restart (start ES again), es-sysrestart (reboot), es-shutdown (power off)."""
    user = pwd.getpwnam(ARCADE_USER)
    fd = os.open("/tmp/" + name, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    os.fchown(fd, user.pw_uid, user.pw_gid)
    os.close(fd)


HOST_RE = re.compile(r"[A-Za-z0-9.\-]+(:[0-9]{1,5})?|\[[0-9A-Fa-f:.]+\](:[0-9]{1,5})?")


IPV4_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})(:[0-9]{1,5})?")


async def pad_addresses(request):
    """The phone controller page's address, two ways: {"name": ..., "ip": ...}. By name: the name this browser
    used, else the arcade's own .local name. By number: the address this browser used if it is a number, else the
    arcade's address on the way to this browser. Phones ask only their DNS server, which often does not know the
    arcade's name (a PC also asks the local network), so the number is the one that always works."""
    host = request.host or ""
    try:
        parts = urlparse("//" + host)
        port, hostname = parts.port, parts.hostname or ""
    except ValueError:
        port, hostname = None, ""
    port = f":{port}" if port and port != 80 else ""
    numeric = bool(IPV4_RE.fullmatch(host)) and not host.startswith("127.")
    if (HOST_RE.fullmatch(host) and hostname and not IPV4_RE.fullmatch(hostname) and ":" not in hostname
            and hostname != "localhost"):
        name = f"http://{host}/pad.html"
    else:
        name = f"http://{socket.gethostname().split('.')[0].lower()}.local{port}/pad.html"
    if numeric:
        return {"name": name, "ip": f"http://{host}/pad.html"}
    ip = None
    client = client_ip(request)
    if IPV4_RE.fullmatch(client) and not client.startswith("127."):
        try:
            proc = await asyncio.create_subprocess_exec("ip", "-4", "route", "get", client, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), 5)
            src = re.search(r"\bsrc (\d{1,3}(?:\.\d{1,3}){3})", out.decode())
            ip = src and src.group(1)
        except (OSError, asyncio.TimeoutError):
            pass
    if not ip:                            # the first address that is not this machine's own or a container's
        ip = next((a for a in sorted(await ipv4_addresses() or ()) if not a.startswith(("127.", "172.17."))), None)
    return {"name": name, "ip": f"http://{ip}{port}/pad.html" if ip else None}


async def pad_url(request):
    return web.json_response(await pad_addresses(request))


# Signing a phone in with the QR code: the phone dialog asks for a code, the QR code carries /auth/qr/<code>,
# and opening that signs the phone in as whoever asked for the code, as a regular user (controller rights only,
# whatever the account's role), then shows the controller. Any number of phones can scan the same code (friends
# joining), for ten minutes at most and only while the dialog is open: closing it ends the code. The dialog
# switches to a new code before the old one runs out. No password is in it. A paired device (a TV with the app) can
# show such a code too: its phones are signed in as controllers of that device, and unpairing it signs them out.
PAD_CODE_SECONDS = 600
PAD_CODE_RE = re.compile(r"[A-Za-z0-9_-]{20,40}")
_pad_codes = {}                           # code -> {"user", "device" (its id, or None), "expires", "phones": how many signed in with it}


async def pad_code_new(request):
    """POST: a new sign-in code for a phone, for the signed-in user (at most five open at a time)."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    user, acct = session_account(request)
    if acct.get("controller"):
        return web.json_response({"error": "Sign in with your password to sign in other phones."}, status=403)
    now = time.time()
    for code in [c for c, v in _pad_codes.items() if v["expires"] < now - 60]:
        del _pad_codes[code]
    mine = sorted((v["expires"], c) for c, v in _pad_codes.items() if v["user"] == user)
    for _, code in mine[:-4]:
        del _pad_codes[code]
    code = secrets.token_urlsafe(18)
    _pad_codes[code] = {"user": user, "device": acct.get("device"), "expires": now + PAD_CODE_SECONDS, "phones": 0}
    return web.json_response({"code": code, "seconds": PAD_CODE_SECONDS})


def _own_code(request):
    v = _pad_codes.get(request.query.get("code", ""))
    return v if v and v["user"] == session_account(request)[0] else None


async def pad_code_state(request):
    """GET ?code=: {"phones": signed in with it so far, "left": seconds it still works}, or {"gone": true}."""
    v = _own_code(request)
    left = int(v["expires"] - time.time()) if v else 0
    if left <= 0:
        return web.json_response({"gone": True})
    return web.json_response({"phones": v["phones"], "left": left})


async def pad_code_drop(request):
    """DELETE ?code=: the phone dialog was closed, so its code stops working now."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if _own_code(request):
        del _pad_codes[request.query["code"]]
    return web.json_response({"ok": True})


async def auth_qr(request):
    """GET /auth/qr/<code> (public): sign this phone in with a one-time code, then show the controller."""
    code, ip = request.match_info["code"], client_ip(request)
    v = _pad_codes.get(code) if PAD_CODE_RE.fullmatch(code) else None
    if v and v.get("device"):             # shown by a paired device: the phone joins as that device's controller
        who, scope = v["device"], "devpad"
        acct = load_devices().get(who)
    else:
        who, scope = v and v["user"], "pad"
        acct = load_users().get(who) if v else None
    if not v:
        note_failure(ip)                  # a code nobody made: counted like a wrong password
    if not v or not acct or v["expires"] < time.time():
        return web.Response(status=303, headers={"Location": "/login?next=%2Fpad.html&qr=expired", "Cache-Control": "no-store"})
    v["phones"] += 1
    resp = web.Response(status=303, headers={"Location": "/pad.html", "Cache-Control": "no-store"})
    set_session_cookie(resp, request, who, acct["key"] if scope == "devpad" else acct["hash"], REMEMBER_SECONDS, True, scope=scope)
    log.info("%s signed in a phone with a QR code (%s)", v["user"], ip)
    return resp


async def qr_pad(request):
    """A QR code (SVG) of the phone controller page's address: ?kind=name (the default) or ?kind=ip; with
    &code= (one of this user's sign-in codes) the address that signs the phone in."""
    url = (await pad_addresses(request)).get("ip" if request.query.get("kind") == "ip" else "name")
    if not url or not shutil.which("qrencode"):
        raise web.HTTPNotFound()
    if request.query.get("code"):
        if not _own_code(request):
            raise web.HTTPNotFound()
        url = url[:-len("/pad.html")] + "/auth/qr/" + request.query["code"]
    proc = await asyncio.create_subprocess_exec("qrencode", "-t", "SVG", "-m", "1", "-o", "-", url,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(), 10)
    if proc.returncode or not out:
        raise web.HTTPNotFound()
    return web.Response(body=out, content_type="image/svg+xml", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------------------------- game list
# The games EmulationStation shows (library.py), with box-art thumbnails, and starting one from the browser.
# RetroPie's EmulationStation has no way to be told to start a game, so the panel does what its own launch
# does, around it: EmulationStation quits, the system's launch command (runcommand) runs in the console shell
# RetroPie started it from, then EmulationStation starts again. That restart is the price: a few seconds after
# the game ends, longer on slower Pis and with bigger game lists.
THUMB_DIR = os.path.join(STATE_DIR, "thumbs")
THUMB_WIDTH = 240
library.DISK = os.path.join(STATE_DIR, "library")      # game lists read before, until their files change
LIBRARY_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library.py")
HELPERS = 2                               # helper processes for game lists and thumbnails asked for now
WARM_DELAY, WARM_EVERY = 30, 6 * 3600     # preparing everything: after the panel starts, then now and then
_launching = asyncio.Lock()
HIDDEN_SYSTEMS = {"retropie"}             # RetroPie's settings menu: not games


def _arcade_home():
    return pwd.getpwnam(ARCADE_USER).pw_dir


# Slow library work (reading a large gamelist.xml, making a thumbnail) runs in helper processes (library.py
# worker), never in this one: its event loop also carries the controllers' input. Each job runs once, however
# many browsers ask for it at the same time, and is not cancelled when one of them goes away.
_helper_idle = None
_helper_jobs = {}


def _helper(job):
    key = json.dumps(job)
    task = _helper_jobs.get(key)
    if task is None:
        task = _helper_jobs[key] = asyncio.ensure_future(_helper_run(key))
    return asyncio.shield(task)


async def _helper_run(key):
    global _helper_idle
    if _helper_idle is None:
        _helper_idle = asyncio.Queue()
        for _ in range(HELPERS):
            _helper_idle.put_nowait(None)
    proc = await _helper_idle.get()
    try:
        if proc is None or proc.returncode is not None:
            proc = await asyncio.create_subprocess_exec(
                "nice", "-n", "5", sys.executable, LIBRARY_PY, "worker", STATE_DIR,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        proc.stdin.write((key + "\n").encode())
        await proc.stdin.drain()
        return (await asyncio.wait_for(proc.stdout.readline(), 60)).strip() == b"1"
    except (asyncio.TimeoutError, OSError, ConnectionError):
        if proc is not None and proc.returncode is None:
            proc.kill()
        proc = None
        return False
    finally:
        _helper_idle.put_nowait(proc)
        _helper_jobs.pop(key, None)


async def _games(home, sid):
    """A system's games: from memory or the disk cache, else read by a helper first."""
    games = await run_blocking(library.games, home, sid, False)
    if games is None:
        await _helper(["games", home, sid])
        games = await run_blocking(library.games, home, sid)     # the helper's list (or read here if it failed)
    return games


async def library_systems(request):
    home = _arcade_home()
    shown = [s for s in library.systems(home) if s["id"] not in HIDDEN_SYSTEMS]
    lists = await asyncio.gather(*(_games(home, s["id"]) for s in shown))
    shapes = await run_blocking(library.art_shapes)     # each system's usual box art shape, for the page's cards
    systems = [{"id": s["id"], "name": s["name"], "count": len(g), "art": shapes.get(s["id"])}
               for s, g in zip(shown, lists) if g]
    return web.json_response({"game": ra.running, "rom": game_info["rom"] if ra.running else None, "systems": systems})


async def library_games(request):
    home, sid = _arcade_home(), request.match_info["system"]
    if sid in HIDDEN_SYSTEMS or not library.system(home, sid):
        raise web.HTTPNotFound()
    games = await _games(home, sid)
    q = request.query.get("q", "").strip().casefold()
    if q:
        games = [g for g in games if q in g["name"].casefold()]
    try:
        offset = max(0, int(request.query.get("offset", 0)))
        limit = min(120, max(1, int(request.query.get("limit", 60))))
    except ValueError:
        raise web.HTTPBadRequest()
    page = [{"id": g["id"], "name": g["name"], "year": g["year"], "genre": g["genre"], "players": g["players"],
             "image": bool(g["image"])} for g in games[offset:offset + limit]]
    return web.json_response({"total": len(games), "games": page})


async def library_image(request):
    """A small JPEG of a game's box art, made once (by a helper, with Pillow) and kept in THUMB_DIR."""
    home, sid, rid = _arcade_home(), request.match_info["system"], request.query.get("id", "")
    s = library.system(home, sid)
    if not s or sid in HIDDEN_SYSTEMS:
        raise web.HTTPNotFound()
    game = next((g for g in await _games(home, sid) if g["id"] == rid), None)
    if not game or not game["image"] or not library.image_allowed(home, s, game["image"]):
        raise web.HTTPNotFound()
    try:
        out = library.thumb_file(THUMB_DIR, game["image"], THUMB_WIDTH)
    except OSError:
        raise web.HTTPNotFound()
    if not os.path.exists(out) and not await _helper(["thumb", game["image"], out, THUMB_WIDTH]):
        raise web.HTTPNotFound()                      # not a picture it can read: the page draws its own
    return web.FileResponse(out, headers={"Cache-Control": "private, max-age=604800", "Content-Type": "image/jpeg"})


async def warm_library(app):
    """Prepare every game list and thumbnail ahead of time (library.py warm), so the Games page opens at once:
    at the lowest CPU and disk priority, and stopped while a game runs."""
    async def once():
        cmd = [sys.executable, LIBRARY_PY, "warm", _arcade_home(), STATE_DIR, str(THUMB_WIDTH), *HIDDEN_SYSTEMS]
        try:
            proc = await asyncio.create_subprocess_exec("nice", "-n", "19", "ionice", "-c", "3", *cmd,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except FileNotFoundError:                     # no ionice
            proc = await asyncio.create_subprocess_exec("nice", "-n", "19", *cmd,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        paused, last = False, ""
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), 2)
            except asyncio.TimeoutError:
                line = None
            if line == b"":
                break
            if line:
                last = line.decode(errors="replace").strip()
            if ra.running != paused:                  # a game started or ended
                paused = ra.running
                proc.send_signal(signal.SIGSTOP if paused else signal.SIGCONT)
        await proc.wait()
        if last.startswith("done "):
            made, art, gone = (last.split() + ["0"])[1:4]
            if made != "0" or gone != "0":
                log.info("box art: made %s thumbnails, removed %s old ones (%s pictures in all)", made, gone, art)

    async def loop():
        await asyncio.sleep(WARM_DELAY)
        while True:
            try:
                await once()
            except Exception as e:                    # never stop the panel over this
                log.warning("preparing the game lists and box art failed: %s", e)
            await asyncio.sleep(WARM_EVERY)
    app["library_warm"] = asyncio.ensure_future(loop())


def _stat(pid):
    """(comm, ppid, pgrp, tpgid) of a process, or None."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
    except OSError:
        return None
    comm = data[data.index("(") + 1:data.rindex(")")]
    fields = data[data.rindex(")") + 2:].split()
    return comm, int(fields[1]), int(fields[2]), int(fields[5])


def _console_shell(es_pid):
    """The login shell on a console (tty1) that RetroPie's autostart runs EmulationStation from, and its tty."""
    pid = es_pid
    while pid > 1:
        st = _stat(pid)
        if not st:
            return None, None
        parent = _stat(st[1])
        if st[0] in ("bash", "sh", "-bash") and parent and parent[0] == "login":
            try:
                tty = os.readlink(f"/proc/{pid}/fd/0")
            except OSError:
                return None, None
            return (pid, tty) if re.fullmatch(r"/dev/tty\d+", tty) else (None, None)
        pid = st[1]
    return None, None


def _shell_waiting(shell):
    """True when the shell is back at its prompt: its process group owns the terminal again."""
    st = _stat(shell)
    return bool(st) and st[3] == st[2]


def _type_into(tty, text):
    """Type into the console as if on its keyboard (TIOCSTI; root)."""
    fd = os.open(tty, os.O_RDWR | os.O_NOCTTY)
    try:
        for b in text.encode():
            fcntl.ioctl(fd, termios.TIOCSTI, bytes([b]))
    finally:
        os.close(fd)


PLAY_SH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "play.sh")
NEXT_GAME = "/tmp/arcade-panel-next-game"   # play.sh starts this when the running game ends (switching games)


def launch_cmd(s, path):
    """The system's launch command for this ROM, filled in as EmulationStation does."""
    cmd = s["command"]
    for k, v in (("%ROM%", shlex.quote(path)), ("%ROM_RAW%", shlex.quote(path)),
                 ("%BASENAME%", shlex.quote(os.path.splitext(os.path.basename(path))[0]))):
        cmd = cmd.replace(k, v)
    return cmd


def launch_line(s, path):
    """The shell line: play.sh with the game (then EmulationStation again, or the next game queued meanwhile).
    The leading space keeps it out of the shell's history."""
    return f" clear; bash {shlex.quote(PLAY_SH)} {shlex.quote(launch_cmd(s, path))}\n"


def _play_running():
    """True while a game started from here runs (play.sh is waiting for it)."""
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if PLAY_SH.encode() in f.read():
                        return True
            except OSError:
                pass
    return False


def _queue_next(cmd):
    """The next game for play.sh, written fresh and owned by the console's user (who removes it)."""
    try:
        os.unlink(NEXT_GAME)
    except FileNotFoundError:
        pass
    fd = os.open(NEXT_GAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    user = pwd.getpwnam(ARCADE_USER)
    os.fchown(fd, user.pw_uid, user.pw_gid)
    with os.fdopen(fd, "w") as f:
        f.write(cmd)


def _drop_next():
    try:
        os.unlink(NEXT_GAME)
    except FileNotFoundError:
        pass


async def library_launch(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if await run_blocking(update.running):
        return web.json_response({"error": UPDATING}, status=409)
    try:
        data = await request.json()
        sid, rid = str(data["system"]), str(data["id"])
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "Bad request."}, status=400)
    home = _arcade_home()
    s = library.system(home, sid)
    path = s and sid not in HIDDEN_SYSTEMS and library.rom_path(s, rid)
    if not path or not s["command"]:
        return web.json_response({"error": "That game is not on the arcade."}, status=404)
    if _launching.locked():
        return web.json_response({"error": "A game is starting already."}, status=409)
    name = game_name(os.path.splitext(os.path.basename(path))[0])
    # done when the game is on screen, or EmulationStation is back (the game did not start)
    starting = (f"Starting {name}…", lambda: game_on_screen() or es_on_screen(), 60)
    async with _launching:
        try:
            return await _launch(request, s, path, rid, sid, starting)
        except BaseException:
            busy_steps()
            raise


async def _launch(request, s, path, rid, sid, starting):
    """The launch itself (under _launching): close what runs, then type the game's command into the console."""
    if await run_blocking(RetroArch.game_running):
        # A game runs: it closes as with "Back to menu", and this one starts. Started from here, play.sh
        # starts the queued game straight away; started from EmulationStation, EmulationStation comes back
        # and the usual start follows.
        from_here = await run_blocking(_play_running)
        if from_here:
            await run_blocking(_queue_next, launch_cmd(s, path))
        busy_steps((f"Closing {game_name(game_info['rom'])}…", None, None))
        ra.running = True
        ra.command("QUIT")
        for _ in range(60):
            await asyncio.sleep(0.25)
            if not await run_blocking(RetroArch.game_running):
                break
        else:
            await run_blocking(_drop_next)
            busy_steps()
            return web.json_response({"error": "The running game did not close, so this one was not started."}, status=409)
        if from_here:
            busy_steps(starting)
            log.info("%s switched to %s (%s) from the browser", session_account(request)[0], rid, sid)
            return web.json_response({"ok": True})
        for _ in range(20):                   # EmulationStation back from the game
            await asyncio.sleep(0.25)
            if _es_pid():
                break
        await asyncio.sleep(1)
    es = _es_pid()
    if not es:
        busy_steps()
        return web.json_response({"error": "EmulationStation is not running."}, status=409)
    shell, tty = _console_shell(es)
    if not shell:
        busy_steps()
        return web.json_response({"error": "This arcade does not start EmulationStation the way RetroPie does "
                                           "(from its console login), so the panel cannot start games."}, status=409)
    busy_steps(("Closing EmulationStation…", None, None))
    os.kill(es, signal.SIGTERM)               # EmulationStation quits (no marker: RetroPie's loop ends)
    for _ in range(60):                       # until the shell is back at its prompt
        await asyncio.sleep(0.25)
        if _es_pid() is None and _shell_waiting(shell):
            break
    else:
        log.warning("starting a game: EmulationStation did not quit in time")
        if _es_pid() is None and _shell_waiting(shell):          # it quit after all: bring it back
            await run_blocking(_type_into, tty, " clear; emulationstation #auto\n")
        busy_steps()
        return web.json_response({"error": "EmulationStation did not close; the game was not started."}, status=500)
    busy_steps(starting)
    await run_blocking(_type_into, tty, launch_line(s, path))
    log.info("%s started %s (%s) from the browser", session_account(request)[0], rid, sid)
    return web.json_response({"ok": True})


async def library_quit(request):
    """Back to menu from the Games page: RetroArch's QUIT, as the in-game button sends it."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if _launching.locked():
        return web.json_response({"error": "A game is starting: wait until it runs."}, status=409)
    if not await run_blocking(RetroArch.game_running):
        return web.json_response({"error": "No game is running."}, status=409)
    ra.running = True
    busy_steps(*quitting_steps())
    ra.command("QUIT")
    log.info("%s quit the game from the browser", session_account(request)[0])
    return web.json_response({"ok": True})


# ---------------------------------------------------------------------------------------------- System page
POWER_FALLBACK = 25      # seconds EmulationStation gets to bring the system down before systemd is asked directly


UPDATING = "An update is running: wait until it is done (Admin Panel > System shows it)."


def _recovery_state():
    return {"updating": update.running(), "interrupted": update.interrupted(), "previous": update.previous(),
            "repair": update.repairable(), "rolledBack": update.rolled_back()}


async def system_get(request):
    st = {"game": ra.running, "es": _es_pid() is not None, "version": update.installed(),
          "releases": update.RELEASES_URL}
    st.update(await run_blocking(_recovery_state))
    return web.json_response(st)


async def update_recover(request):
    """POST {action: rollback | repair}: put back the previous version, or install the installed one again."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    try:
        action = (await request.json())["action"]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "Bad request."}, status=400)
    if action not in ("rollback", "repair"):
        return web.json_response({"error": "Unknown action."}, status=400)
    if _updating.locked():
        return web.json_response({"error": "An update is already starting."}, status=409)
    async with _updating:
        refused = await run_blocking(_update_refused)
        if refused is not None:
            return refused
        try:
            await run_blocking(update.start_rollback if action == "rollback" else update.start_repair)
        except update.UpdateError as e:
            return web.json_response({"error": str(e)}, status=409)
    log.info("%s: %s", session_account(request)[0],
             "putting back the previous web panel version" if action == "rollback" else "repairing the web panel")
    return web.json_response({"ok": True})


# Updates (update.py): the arcade downloads the newest release itself, or the browser sends a release ZIP that
# was downloaded on the phone or PC (an arcade without internet). Either way install.sh runs in a service of
# its own, which survives it restarting this one; the page follows it through /api/system/update.
async def update_status(request):
    st = await run_blocking(update.status)
    if _fetching:                       # before install.sh runs: the arcade downloading the release
        st["download"] = dict(_fetching)
    return web.json_response(st)


def _update_refused():
    if ra.running:
        return web.json_response({"error": "A game is running: quit it first."}, status=409)
    if update.running():
        return web.json_response({"error": "An update is already running."}, status=409)
    return None


_updating = asyncio.Lock()              # one update request at a time: each one replaces the files in update/
_fetching = {}                          # while the arcade downloads a release: {"done": bytes, "total": bytes}


def _fetched(done, total):              # update.download's progress, from its thread
    _fetching.update(done=done, total=total)


def _unpack_and_start(zip_path):
    folder = update.unpack(zip_path)
    update.start(folder)
    return update.version_of(folder)


async def update_download(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if _updating.locked():
        return web.json_response({"error": "An update is already starting."}, status=409)
    async with _updating:
        refused = await run_blocking(_update_refused)
        if refused is not None:         # not `if refused`: older aiohttp (3.5) counts an empty response as false
            return refused
        try:
            release = await run_blocking(update.latest)
            if not update.is_newer(release["tag"], update.installed()) and update.installed():
                return web.json_response({"error": "The web panel is up to date (%s)." % update.installed()}, status=409)
            _fetching.update(done=0, total=release.get("size") or 0)
            try:
                zip_path = await run_blocking(update.download, release, 60, _fetched)
                version = await run_blocking(_unpack_and_start, zip_path)
            finally:
                _fetching.clear()
        except update.UpdateError as e:
            return web.json_response({"error": str(e), "offline": e.offline}, status=502)
    log.info("%s: updating the web panel to %s (downloaded by the arcade)", session_account(request)[0], version)
    return web.json_response({"ok": True, "version": version})


async def update_upload(request):
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    if _updating.locked():
        return web.json_response({"error": "An update is already starting."}, status=409)
    async with _updating:
        refused = await run_blocking(_update_refused)
        if refused is not None:
            return refused
        chunks, size = [], 0              # read as a stream: larger than aiohttp's default body limit
        while True:
            chunk = await request.content.read(1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > update.MAX_ZIP:
                return web.json_response({"error": "That file is too big to be a RetroPie-Web release."}, status=413)
            chunks.append(chunk)
        try:
            zip_path = await run_blocking(update.save, chunks, request.headers.get("X-Release-Digest"))
            version = await run_blocking(_unpack_and_start, zip_path)
        except update.UpdateError as e:
            return web.json_response({"error": str(e)}, status=400)
    log.info("%s: updating the web panel to %s (a ZIP sent from the browser)", session_account(request)[0], version or "a development version")
    return web.json_response({"ok": True, "version": version})


async def _systemctl(*args):
    proc = await asyncio.create_subprocess_exec("systemctl", *args, stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.PIPE)
    _, err = await asyncio.wait_for(proc.communicate(), 30)
    return proc.returncode, err.decode(errors="replace").strip()


async def system_power(request):
    """Restart EmulationStation, or restart or shut down the arcade. With EmulationStation running and no game,
    that goes through it like its own Quit menu (it saves its data first); otherwise straight to systemd."""
    if not request.headers.get("Origin") or not same_origin(request):
        return web.Response(status=403, text="bad origin")
    try:
        action = (await request.json())["action"]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "Bad request."}, status=400)
    if action not in ("restart-es", "reboot", "poweroff"):
        return web.json_response({"error": "Unknown action."}, status=400)
    if await run_blocking(update.running):
        return web.json_response({"error": UPDATING}, status=409)
    who = session_account(request)[0]
    pid = _es_pid()
    if action == "restart-es":
        if ra.running:
            return web.json_response({"error": "A game is running: quit it first."}, status=409)
        if not pid:
            return web.json_response({"error": "EmulationStation is not running."}, status=409)
        es_marker("es-restart")
        busy_steps(("Restarting EmulationStation…", after_change(es_on_screen), 60))
        os.kill(pid, signal.SIGTERM)
        log.info("%s restarted EmulationStation", who)
        return web.json_response({"ok": True})
    what = "restarting" if action == "reboot" else "shutting down"
    busy_steps(("Restarting the arcade…" if action == "reboot" else "The arcade is shutting down…", None, None))
    if pid and not ra.running:
        es_marker("es-sysrestart" if action == "reboot" else "es-shutdown")
        os.kill(pid, signal.SIGTERM)
        log.info("%s: %s the arcade through EmulationStation", who, what)

        async def fallback():                 # still here: EmulationStation did not do it
            await asyncio.sleep(POWER_FALLBACK)
            log.warning("EmulationStation did not %s the arcade: asking systemd", "restart" if action == "reboot" else "shut down")
            await _systemctl("--no-block", action)
        request.app["power_fallback"] = asyncio.ensure_future(fallback())
        return web.json_response({"ok": True})
    code, err = await _systemctl("--no-block", action)
    if code:
        busy_steps()
        log.warning("%s the arcade failed: %s", what, err)
        return web.json_response({"error": "That did not work: " + (err or "systemctl failed") + "."}, status=500)
    log.info("%s: %s the arcade%s", who, what, " (a game was running)" if ra.running else "")
    return web.json_response({"ok": True})


def make_app():
    app = web.Application(middlewares=[require_session])
    app.on_startup.append(watch_game)
    app.on_startup.append(watch_addresses)
    app.on_startup.append(warm_library)
    app.add_routes([
        web.get("/auth/check", auth_check), web.get("/auth/status", auth_status),
        web.post("/auth/login", auth_login), web.post("/auth/logout", auth_logout),
        web.post("/auth/password", auth_password),
        web.get("/auth/appearance", appearance_get), web.get("/auth/appearance.js", appearance_js),
        web.get("/auth/tv.js", tv_js),
        web.get("/auth/hello", auth_hello),
        web.post("/auth/pair", auth_pair_new), web.get("/auth/pair/{request}", auth_pair_state),
        web.delete("/auth/pair/{request}", auth_pair_cancel), web.get("/auth/device", auth_device),
        web.delete("/auth/device", auth_device_forget),
        web.get("/auth/appearance/{which:logo|icon}", appearance_image),
        web.get("/ws", ws_handler), web.get("/status", status),
        web.get("/api/audio", audio_get), web.post("/api/audio", audio_mute),
        web.post("/api/clientlog", client_log), web.get("/api/mjpeg", mjpeg),
        web.get("/api/cabinet", cabinet_get), web.put("/api/cabinet/layout", cabinet_layout),
        web.get("/api/cabinet/listen", cabinet_listen), web.post("/api/cabinet/apply", cabinet_apply),
        web.post("/api/cabinet/undo", cabinet_undo), web.post("/api/cabinet/restart-es", cabinet_restart_es),
        web.post("/api/cabinet/release", cabinet_release),
        web.get("/internal/game-{what:start|end}", internal_game),
        web.get("/api/system", system_get), web.post("/api/system/power", system_power),
        web.get("/api/qr/pad", qr_pad), web.get("/api/pad-url", pad_url),
        web.post("/api/pad-code", pad_code_new), web.get("/api/pad-code", pad_code_state),
        web.delete("/api/pad-code", pad_code_drop),
        web.get("/auth/qr/{code}", auth_qr),
        web.get("/api/system/update", update_status), web.post("/api/system/update/download", update_download),
        web.post("/api/system/update/upload", update_upload), web.post("/api/system/update/recover", update_recover),
        web.get("/api/library", library_systems), web.get("/api/library/{system}", library_games),
        web.get("/api/library/{system}/image", library_image), web.post("/api/library/launch", library_launch),
        web.post("/api/library/quit", library_quit),
        web.get("/api/users", users_get), web.post("/api/users", users_add),
        web.put("/api/users/{name}", users_change), web.delete("/api/users/{name}", users_delete),
        web.get("/api/devices", devices_get), web.post("/api/devices/pair", devices_pair),
        web.post("/api/devices/refuse", devices_refuse),
        web.put("/api/devices/{id}", devices_change), web.delete("/api/devices/{id}", devices_delete),
        web.put("/api/appearance", appearance_set),
        web.put("/api/appearance/{which:logo|icon}", appearance_upload),
        web.delete("/api/appearance/{which:logo|icon}", appearance_remove),
    ])
    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.makedirs(STATE_DIR, exist_ok=True)
    session_secret()
    if not load_users():
        log.warning("no panel accounts in %s yet: run  sudo arcade-panel-passwd USERNAME --admin", LOGIN_FILE)
    web.run_app(make_app(), host="127.0.0.1", port=8890, print=None)


def add_own_es_config():
    """For the installer: when EmulationStation knows no joystick at all, add a config for the web controller's
    own "Arcade Panel Pad" (found by its name), so the menus work with it right away. Backs the file up first."""
    if es_configs():
        print("EmulationStation already knows a joystick: the web controller copies it")
        return
    lines = "".join(f'    <input name="{n}" type="{t}" id="{i}" value="{v}" />\n' for n, (t, i, v) in DEFAULT_INPUTS.items())
    block = (f'  <inputConfig type="joystick" deviceName="{OWN_NAME}" deviceGUID="06000000417263616465205061640000">\n'
             f'{lines}  </inputConfig>\n')
    try:
        with open(ES_INPUT) as f:
            text = f.read()
    except FileNotFoundError:
        text = '<?xml version="1.0"?>\n<inputList>\n</inputList>\n'
    if "</inputList>" not in text:
        raise SystemExit(f"{ES_INPUT} does not look like EmulationStation's input config; not changed")
    new = text.replace("</inputList>", block + "</inputList>", 1).encode()
    if os.path.exists(ES_INPUT):
        shutil.copy2(ES_INPUT, ES_INPUT + ".before-arcade-panel")
        write_like(ES_INPUT, new)
    else:
        os.makedirs(os.path.dirname(ES_INPUT), exist_ok=True)
        with open(ES_INPUT, "wb") as f:
            f.write(new)
        user = pwd.getpwnam(ARCADE_USER)
        os.chown(ES_INPUT, user.pw_uid, user.pw_gid)
    print(f"added the web controller ({OWN_NAME}) to {ES_INPUT}")


# RETRO_DEVICE_SUBCLASS(RETRO_DEVICE_ANALOG, 1): the DualShock, in PCSX ReARMed and in Beetle PSX
PSX_DUALSHOCK = "517"
PCSX_CORE = "PCSX-ReARMed"            # the core's library name: RetroArch keeps its remaps in a folder of that name


def psx_dualshock():
    """For the installer: PlayStation games (PCSX ReARMed, RetroPie's default) get a DualShock for players 1 and 2
    (two analog sticks, L3 / R3) instead of the core's default digital pad, unless a controller type is chosen
    already. RetroArch reads the controller type only from remap files (input_libretro_device_pN in a .rmp; in
    retroarch.cfg it is ignored), so it goes in the core's remap file, which RetroArch loads for every game of that
    core. Like the real one the DualShock starts in digital mode; games that need the sticks switch it to analog,
    and L1 + R1 + Select switches it by hand."""
    system = os.path.join(CONFIGS, "psx")
    if not os.path.isdir(system):
        print("no PlayStation configs (psx): nothing to set")
        return
    values = {**ra_read(os.path.join(CONFIGS, "all", "retroarch.cfg")), **ra_read(os.path.join(system, "retroarch.cfg"))}
    folder = values.get("input_remapping_directory") or ""
    if not os.path.isabs(folder):             # RetroPie gives every system its own (configs/<system>/)
        print(f"PlayStation games: no plain path for RetroArch's remaps ({folder!r}), DualShock not set")
        return
    path = os.path.join(folder, PCSX_CORE, PCSX_CORE + ".rmp")
    have = ra_read(path)
    todo = {f"input_libretro_device_p{p}": PSX_DUALSHOCK for p in (1, 2) if not have.get(f"input_libretro_device_p{p}")}
    if not todo:
        print(f"PlayStation games: controller type already set in {path}, kept")
        return
    owner = os.stat(system)                   # RetroArch runs as the arcade user and may rewrite the file
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        write_like(path, ra_update(text, todo).encode())
    else:
        new_dirs, d = [], os.path.dirname(path)
        while not os.path.isdir(d):
            new_dirs.append(d)
            d = os.path.dirname(d)
        for d in reversed(new_dirs):
            os.mkdir(d)
            os.chown(d, owner.st_uid, owner.st_gid)
        with open(path, "w") as f:
            f.write("".join(f'{k} = "{v}"\n' for k, v in todo.items()))
        os.chown(path, owner.st_uid, owner.st_gid)
    who = "players 1 and 2" if len(todo) == 2 else "player " + next(iter(todo))[-1]
    print(f"PlayStation games: a DualShock for {who} ({path})")
    if values.get("auto_remaps_enable") == "false":
        print("  note: auto_remaps_enable is off in RetroArch, so it does not load that file")


if __name__ == "__main__":
    if sys.argv[1:] == ["--add-es-config"]:
        add_own_es_config()
    elif sys.argv[1:] == ["--psx-dualshock"]:
        psx_dualshock()
    else:
        main()
