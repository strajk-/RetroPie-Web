#!/usr/bin/env python3
"""The web panel's menu on the arcade's screen, for Batocera: "Web Panel" in Ports opens it full screen
(ports/Web Panel.sh).

What the RetroPie menu entry (app/menu/arcade-panel-menu) does, on Batocera: the panel's address with a QR code for
phones, its users (add, roles, passwords, remove), updates (check for one, put back the previous version, repair,
each with its progress on the screen), restarts of the panel or its stream, and how the panel runs. It works even
when the web panel does not.

Its menus are dialog's; a controller works them through the keys that Web Panel.sh.keys gives its buttons (B
chooses and A goes back, as everywhere in Batocera; the d-pad moves). Batocera's evmapy types those keys for the
controllers that were there when the entry started (players 1 to 4); this menu reads every other controller itself,
also one plugged in while it is open, and types the same keys for it (see NewControllers). Names and passwords are
typed on a small on-screen keyboard, or on a real keyboard. The RetroPie menu draws its keyboard with curses;
Batocera's Python has no curses, so this one draws with the terminal's own escape codes."""
import json
import os
import re
import select
import shutil
import subprocess
import sys
import termios
import threading
import time
import tty
import urllib.request
import xml.etree.ElementTree as ET

BASE = os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web")
APP = os.environ.get("ARCADE_APP_DIR", os.path.join(BASE, "app"))
sys.path.insert(0, APP)
import accounts                         # noqa: E402  (the panel's own, in app/)
import update                           # noqa: E402

SERVICE = os.path.join(BASE, "bin", "retropie-web")
LOG = "/userdata/system/logs/retropie-web.log"
ES_DIR = "/userdata/system/configs/emulationstation"
ROLE = {"admin": "Administrator", "user": "Regular user"}


def es_buttons_switched():
    """True when EmulationStation's "Switch confirm & cancel buttons" is on (there A chooses, here B still does)."""
    try:
        node = ET.parse(os.path.join(ES_DIR, "es_settings.cfg")).getroot().find("bool[@name='InvertButtons']")
    except (OSError, ET.ParseError):
        return False
    return node is not None and node.get("value") == "true"


# B and A are Batocera's names for the buttons, the ones that choose and go back in EmulationStation: on a pad with
# A printed on its lower button, that lower button is Batocera's B. (At most 90 characters: dialog writes the line
# from the second column, and xterm -fs 16 has 98 columns on a 1280-wide screen.)
BACKTITLE = "RetroPie-Web: the arcade's web panel     B: choose   A: back" + (
    ", swapped in EmulationStation" if es_buttons_switched() else ", as in EmulationStation")


# ---------------------------------------------------------------------------------------------- dialog
def dialog(*args):
    """Run dialog; returns (exit code, answer). The screen goes to the terminal, the answer comes on stderr."""
    p = subprocess.run(["dialog", "--backtitle", BACKTITLE, *args], stderr=subprocess.PIPE)
    return p.returncode, p.stderr.decode(errors="replace").strip()


def menu(title, text, items, cancel="Back", tags=False):
    """items: [(tag, label)]; returns the chosen tag or None. The tags are shown only with tags=True."""
    flat = [x for item in items for x in item]
    rows = min(len(items), 12)
    rc, out = dialog("--title", title, "--cancel-label", cancel, *([] if tags else ["--no-tags"]),
                     "--menu", text, str(rows + 8 + len(text) // 64), "70", str(rows), *flat)
    return out if rc == 0 else None


def message(title, text, height=10):
    dialog("--title", title, "--msgbox", text, str(height), "70")


def confirm(title, text):
    return dialog("--title", title, "--yesno", text, "10", "70")[0] == 0


class Gauge:
    """dialog's progress bar on the screen: show(percent, text) redraws it, close() ends it."""
    def __init__(self, title, text):
        self.proc = subprocess.Popen(["dialog", "--backtitle", BACKTITLE, "--title", title, "--gauge", text, "11", "70",
                                      "0"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
        self.last = None

    def show(self, percent, text):
        if (percent, text) == self.last:
            return
        self.last = (percent, text)
        try:
            self.proc.stdin.write("XXX\n%d\n%s\nXXX\n" % (max(0, min(100, percent)), text))
            self.proc.stdin.flush()
        except OSError:
            pass

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait()


# ---------------------------------------------------------------------------------------------- keys
# what the terminal sends for the keys that Web Panel.sh.keys gives the buttons (and a real keyboard's)
KEYS = {"\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left",
        "\x1bOA": "up", "\x1bOB": "down", "\x1bOC": "right", "\x1bOD": "left",
        "\r": "enter", "\n": "enter", "\x7f": "delete", "\x08": "delete", "\t": "tab", "\x1b": "esc",
        "\x1b[5~": "pageup", "\x1b[6~": "pagedown"}


def read_keys(fd):
    """The keys pressed since the last call (waits for at least one), each a name from KEYS or a typed character."""
    data = os.read(fd, 64).decode(errors="replace")
    out, i = [], 0
    while i < len(data):
        if data.startswith("\x1b[", i):                           # parameters, then one final character (@ to ~)
            j = i + 2
            while j < len(data) and not "@" <= data[j] <= "~":
                j += 1
            seq, i = data[i:j + 1], j + 1
        elif data.startswith("\x1bO", i) and i + 2 < len(data):   # (the arrows in the terminal's application mode)
            seq, i = data[i:i + 3], i + 3
        else:
            seq, i = data[i], i + 1
        name = KEYS.get(seq)
        if name is None and len(seq) == 1 and seq.isprintable():
            name = seq
        if name:
            out.append(name)
    return out


def wait_key():
    """Until a key (a button, through the keys file) is pressed."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        os.read(fd, 64)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


class Keyboard:
    """A small on-screen keyboard. D-pad: move. B (Enter): press the key. Y (Backspace): delete. X or Select (Tab):
    capitals. A (Esc): cancel. On a real keyboard, just type: Enter then lands on Done."""
    ROWS = ["abcdefghijklm", "nopqrstuvwxyz", "0123456789-_.", "!@#$%&*+=?/:,"]
    ACTIONS = ["Capitals", "Space", "Delete", "Done", "Cancel"]

    def __init__(self, title, label, minchars):
        self.title, self.label, self.minchars = title, label, minchars
        self.text, self.upper, self.row, self.col, self.note = "", False, 0, 0, ""

    def keys(self, row):
        if row < len(self.ROWS):
            return [c.upper() if self.upper else c for c in self.ROWS[row]]
        return self.ACTIONS

    def draw(self):
        rev, bold, dim, off = "\x1b[7m", "\x1b[1m", "\x1b[2m", "\x1b[0m"
        out = ["\x1b[2J\x1b[H\n", "  " + bold + self.title + off + "\n\n", "  " + self.label + ":\n",
               "  " + rev + "[ " + self.text + "_" + " " * max(0, 34 - len(self.text)) + "]" + off + "\n\n"]
        for r in range(len(self.ROWS) + 1):
            line = "  "
            for c, key in enumerate(self.keys(r)):
                line += (rev if (r, c) == (self.row, self.col) else "") + " %s " % key + off + " "
            out.append(line + "\n\n")
        out.append("\n  " + dim + "D-pad: move   B: press   Y: delete   X: capitals   A: cancel" + off + "\n")
        out.append("  " + dim + "With a keyboard: just type, then Enter." + off + "\n")
        if self.note:
            out.append("\n  " + bold + self.note + off + "\n")
        sys.stdout.write("".join(out).replace("\n", "\r\n"))
        sys.stdout.flush()

    def done(self):
        if len(self.text) < self.minchars:
            self.note = "At least %d characters, please." % self.minchars
            return False
        return True

    def handle(self, k):
        """One key; returns the text when done, False when cancelled, None to go on."""
        rows = len(self.ROWS) + 1
        if k in ("up", "down"):
            self.row = (self.row + (1 if k == "down" else -1)) % rows
            self.col = min(self.col, len(self.keys(self.row)) - 1)
        elif k in ("left", "right"):
            self.col = (self.col + (1 if k == "right" else -1)) % len(self.keys(self.row))
        elif k == "enter":
            key = self.keys(self.row)[self.col]
            if self.row < len(self.ROWS):
                if len(self.text) < 64:
                    self.text += key
            elif key == "Capitals":
                self.upper = not self.upper
            elif key == "Space":
                self.text += " "
            elif key == "Delete":
                self.text = self.text[:-1]
            elif key == "Done" and self.done():
                return self.text
            elif key == "Cancel":
                return False
        elif k == "delete":
            self.text = self.text[:-1]
        elif k == "tab":
            self.upper = not self.upper
        elif k == "esc":
            return False
        elif len(k) == 1 and len(self.text) < 64:          # a real keyboard: type, then Enter = Done
            self.text += k
            self.row, self.col = len(self.ROWS), self.ACTIONS.index("Done")
        return None

    def run(self):
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        sys.stdout.write("\x1b[?25l")
        try:
            tty.setraw(fd)
            while True:
                self.draw()
                for k in read_keys(fd):
                    self.note = ""
                    result = self.handle(k)
                    if result is not None:
                        return result or None
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            sys.stdout.write("\x1b[?25h\x1b[2J\x1b[H")
            sys.stdout.flush()


def type_text(title, label, minchars=1):
    """A name or password, typed on the on-screen keyboard or a keyboard. None = cancelled."""
    return Keyboard(title, label, minchars).run()


# ---------------------------------------------------------------------------------------------- controllers
# Batocera's evmapy types the keys of Web Panel.sh.keys for the controllers that were there when the entry started
# (players 1 to 4). Batocera never gives it one plugged in later. When one of its own is unplugged and plugged in
# again, Batocera's launcher gives it back to evmapy a few seconds later, but not always (on the test VMs it sometimes
# did not, and evmapy had lost it). So NewControllers reads every controller evmapy does not hold open and types the
# same keys for it through a keyboard of its own, as evmapy does. Each time the launcher gives evmapy controllers, it
# stops evmapy, writes evmapy's config for each one (/var/run/evmapy/eventN.json, named after its device file) and
# starts evmapy again, which opens the controllers that have one (seconds later on a slow machine); evmapy opens
# controllers at no other time.
KEYS_FILE = os.environ.get("WEBPANEL_KEYS", "/userdata/roms/ports/Web Panel.sh.keys")
EVMAPY_DIR = "/var/run/evmapy"
ES_INPUT = (os.path.join(ES_DIR, "es_input.cfg"), "/usr/share/emulationstation/es_input.cfg")   # the user's first
MENU_LOG = "/tmp/webpanel-menu.log"
# what Web Panel.sh.keys gives each button (Batocera's names), when it cannot be read
DEFAULT_ACTIONS = {"b": "KEY_ENTER", "start": "KEY_ENTER", "a": "KEY_ESC", "select": "KEY_TAB", "x": "KEY_TAB",
                   "y": "KEY_BACKSPACE", "pageup": "KEY_PAGEUP", "pagedown": "KEY_PAGEDOWN", "up": "KEY_UP",
                   "down": "KEY_DOWN", "left": "KEY_LEFT", "right": "KEY_RIGHT", "joystick1up": "KEY_UP",
                   "joystick1down": "KEY_DOWN", "joystick1left": "KEY_LEFT", "joystick1right": "KEY_RIGHT"}
EV_KEY, EV_ABS, ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y, ABS_HAT3Y = 1, 3, 0, 1, 0x10, 0x11, 0x17
BTN_JOYSTICK, KEY_MAX, KEY_EXIT = 0x120, 0x2ff, 174
HAT_VALUES = {1: (1, -1, "up"), 4: (1, 1, "down"), 8: (0, -1, "left"), 2: (0, 1, "right")}   # (Y?, sign, name)
# a controller EmulationStation has no config for: a standard gamepad (Batocera's B is the lower button)
STANDARD = {0x130: "b", 0x131: "a", 0x133: "y", 0x134: "x", 0x136: "pageup", 0x137: "pagedown", 0x13a: "select",
            0x13b: "start", 0x13c: "hotkey"}


def note(text):
    try:
        with open(MENU_LOG, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")
    except OSError:
        pass


def load_actions(ecodes):
    """{button name: [key codes]} from Web Panel.sh.keys (player 1's single buttons), else DEFAULT_ACTIONS."""
    actions = {}
    try:
        with open(KEYS_FILE) as f:
            for a in json.load(f).get("actions_player1", []):
                targets = a.get("target")
                targets = [targets] if isinstance(targets, str) else targets
                if a.get("type") == "key" and isinstance(a.get("trigger"), str) and targets:
                    actions[a["trigger"]] = [ecodes[k] for k in targets]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        actions = {}
    return actions or {name: [ecodes[key]] for name, key in DEFAULT_ACTIONS.items()}


def evmapy_nodes():
    """The controllers evmapy reads now: (device number, inode) of each /dev/input/event* it holds open. (It keeps
    an unplugged one's file open, but that is the old inode: one plugged in under the same name is not among them.)"""
    out = set()
    for pid in os.listdir("/proc"):
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                argv = f.read().split(b"\0")[:2]
        except (OSError, ValueError):
            continue
        if not any(a == b"evmapy" or a.endswith(b"/evmapy") for a in argv):
            continue
        fds = "/proc/%s/fd" % pid
        try:
            names = os.listdir(fds)
        except OSError:
            continue
        for fd in names:
            try:
                if os.readlink(os.path.join(fds, fd)).startswith("/dev/input/event"):
                    st = os.stat(os.path.join(fds, fd))
                    out.add((st.st_rdev, st.st_ino))
            except OSError:
                pass
    return out


def evmapy_configured(path):
    """True when Batocera's launcher has written an evmapy config for this device file: evmapy reads the controller,
    or opens it once it has started. Without one, evmapy does not read it (and will not before the launcher writes
    one)."""
    return os.path.exists(os.path.join(EVMAPY_DIR, os.path.basename(path) + ".json"))


def sdl_guid(info):
    """The controller's GUID as Batocera's EmulationStation writes it (bus, vendor, product, version)."""
    return "".join("%02x%02x0000" % (v & 0xff, v >> 8 & 0xff) for v in (info.bustype, info.vendor, info.product,
                                                                        info.version))


def es_config(roots, name, guid):
    """The controller's inputs from EmulationStation's configs, {name: (type, id, value, code or None)}, found as
    Batocera finds them for a game: name and GUID, else the GUID, else the name; each in the user's file first."""
    def same(g):                         # (bytes 2-3 may hold a checksum of the name in newer SDLs)
        g = (g or "").lower()
        return len(g) == 32 and g[:4] + g[8:] == guid[:4] + guid[8:]
    tests = (lambda c: same(c.get("deviceGUID")) and c.get("deviceName") == name,
             lambda c: same(c.get("deviceGUID")), lambda c: c.get("deviceName") == name)
    for test in tests:
        for root in roots:
            for cfg in root.findall("inputConfig"):
                if cfg.get("type") == "joystick" and test(cfg):
                    inputs = {}
                    for i in cfg.findall("input"):
                        try:
                            code = i.get("code")
                            inputs[i.get("name")] = (i.get("type"), int(i.get("id")), int(i.get("value")),
                                                     int(code) if code is not None else None)
                        except (TypeError, ValueError):
                            pass
                    return inputs
    return {}


class Pad:
    """One controller the menu reads: its events as Batocera's button names (b, start, up, joystick1up...), the way
    its EmulationStation config says. That config numbers buttons and axes as SDL does (button codes from
    BTN_JOYSTICK up, then the ones below; axes in code order without the hats); Batocera's also carries each one's
    evdev code, used when the controller has that code."""

    def __init__(self, dev, config, node=None):
        self.dev, self.node, self.down, self.holding = dev, node, set(), {}
        caps = dev.capabilities(absinfo=True)
        keys = set(caps.get(EV_KEY, []))
        absinfo = dict(caps.get(EV_ABS, []))
        order = [c for c in range(BTN_JOYSTICK, KEY_MAX) if c in keys] + [c for c in range(BTN_JOYSTICK) if c in keys]
        axes = [c for c in sorted(absinfo) if not ABS_HAT0X <= c <= ABS_HAT3Y]
        self.buttons, self.axes = {}, {}                 # code -> [name], code -> [(sign, name)]
        for name, (kind, idx, value, code) in config.items():
            if kind == "button":
                c = code if code in keys else order[idx] if 0 <= idx < len(order) else None
                if c is not None:
                    self.buttons.setdefault(c, []).append(name)
            elif kind == "axis":
                c = code if code in absinfo and not ABS_HAT0X <= code <= ABS_HAT3Y else \
                    axes[idx] if 0 <= idx < len(axes) else None
                if c is None:
                    continue
                sign = 1 if value > 0 else -1
                pairs = [(sign, name)]
                for one, other in (("up", "down"), ("left", "right")):     # ES keeps a stick's up and left only
                    if name.startswith("joystick") and name.endswith(one):
                        pairs.append((-sign, name[:-len(one)] + other))
                self.axes.setdefault(c, []).extend(pairs)
            elif kind == "hat" and value in HAT_VALUES and 0 <= idx < 4:
                is_y, sign, _ = HAT_VALUES[value]
                self.axes.setdefault(ABS_HAT0X + 2 * idx + is_y, []).append((sign, name))
        if not config:                                   # no config: a standard gamepad, its d-pad and left stick
            self.buttons = {c: [n] for c, n in STANDARD.items() if c in keys}
            for code, names in ((ABS_HAT0X, ("left", "right")), (ABS_HAT0Y, ("up", "down")),
                                (ABS_X, ("joystick1left", "joystick1right")), (ABS_Y, ("joystick1up", "joystick1down"))):
                if code in absinfo:
                    self.axes[code] = [(-1, names[0]), (1, names[1])]
        self.range = {c: ((i.max + i.min) / 2, max(1, (i.max - i.min) / 2)) for c, i in absinfo.items()}

    def handle(self, ev):
        """[(name, pressed)] for one input event. A stick counts beyond half way (evmapy's limit), let go below 40 %."""
        out = []
        if ev.type == EV_KEY and ev.code in self.buttons and ev.value in (0, 1):
            out = [(n, ev.value == 1) for n in self.buttons[ev.code] if (n in self.down) != (ev.value == 1)]
        elif ev.type == EV_ABS and ev.code in self.axes:
            mid, half = self.range[ev.code]
            rel = (ev.value - mid) / half
            for sign, name in self.axes[ev.code]:
                held = name in self.down
                on = rel * sign > (0.4 if held else 0.5)
                if on != held:
                    out.append((name, on))
        for name, on in out:
            (self.down.add if on else self.down.discard)(name)
        return out


class NewControllers(threading.Thread):
    """Reads the controllers evmapy does not have (plugged in after the start, past player 4, or lost by evmapy)
    and types Web Panel.sh.keys' keys for them through its own virtual keyboard, as evmapy does; Hotkey + Start gives
    KEY_EXIT, which Batocera's hotkeygen turns into the port's quit, as with player 1's controller. Every half second
    it looks at the controllers again, and lets go of those evmapy has opened. A controller Batocera gives (back) to
    evmapy is read here until evmapy has opened it, so it works all along, and no press is typed twice: while
    evmapy has a config for a controller read here, the menu looks at evmapy's open files before typing each press,
    and lets the controller go once evmapy has it. (It reads the press first and looks after: evmapy gets only the
    presses made after it opened the controller.)"""

    def __init__(self):
        super().__init__(daemon=True)
        import evdev                                     # ships with Batocera (evmapy and hotkeygen use it)
        self.evdev = evdev
        self.actions = load_actions(evdev.ecodes.ecodes)
        codes = sorted({c for cs in self.actions.values() for c in cs} | {KEY_EXIT})
        self.ui = evdev.UInput({EV_KEY: codes}, name="RetroPie-Web menu keys")
        self.roots = None                                # EmulationStation's configs, read when first needed
        # a node is one device file: (device number, inode); a controller plugged in again gets a new one
        self.known = {}                                  # path -> (node, (name, guid) or None if not a controller)
        self.pads = {}                                   # path -> Pad, the controllers read here
        self.held = {}                                   # key code -> how many presses hold it down

    def identify(self, path):
        """(name, guid) for a controller (udev's ID_INPUT_JOYSTICK, as Batocera decides), else None."""
        try:
            st = os.stat(path)
            dev = self.evdev.InputDevice(path)
        except OSError:
            return None
        try:
            if dev.name == "RetroPie-Web menu keys":
                return None
            try:
                with open("/run/udev/data/c%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev))) as f:
                    joystick = "E:ID_INPUT_JOYSTICK=1" in f.read().split("\n")
            except OSError:                              # (udev has not seen it yet)
                joystick = any(BTN_JOYSTICK <= k <= 0x13f for k in dev.capabilities().get(EV_KEY, []))
            return (dev.name, sdl_guid(dev.info)) if joystick else None
        finally:
            dev.close()

    def scan(self):
        present, listed = {}, set(self.evdev.list_devices())
        for path in listed:
            try:
                st = os.stat(path)
            except OSError:
                continue
            node = (st.st_rdev, st.st_ino)
            if self.known.get(path, (None,))[0] != node:           # (a new node, or a name used again)
                self.known[path] = (node, self.identify(path))
            if self.known[path][1]:
                present[path] = self.known[path]
        for path in set(self.known) - listed:
            del self.known[path]
        nodes = {node for node, _ in present.values()}
        for path in [p for p, pad in self.pads.items() if pad.node not in nodes]:
            self.drop(path, "unplugged")
        evmapy = evmapy_nodes() if present else set()
        for path, (node, ident) in sorted(present.items()):
            # (starting, evmapy opens every device for a moment, and keeps those it has a config for)
            if node in evmapy and evmapy_configured(path):
                if path in self.pads:
                    self.drop(path, "evmapy has it")
            elif path not in self.pads:
                self.take(path, node, ident)

    def take(self, path, node, ident):
        if self.roots is None:
            self.roots = []
            for file in ES_INPUT:
                try:
                    self.roots.append(ET.parse(file).getroot())
                except (OSError, ET.ParseError):
                    pass
        try:
            dev = self.evdev.InputDevice(path)
        except OSError:
            return
        config = es_config(self.roots, *ident)
        self.pads[path] = Pad(dev, config, node)
        note("reads %s (%s): %s%s" % (path, ident[0].strip(), "its EmulationStation config" if config else
                                      "no EmulationStation config, as a standard gamepad",
                                      "; evmapy has a config for it" if evmapy_configured(path) else ""))

    def drop(self, path, why):
        pad = self.pads.pop(path)
        for name in list(pad.holding):
            self.send(pad, name, False)
        try:
            pad.dev.close()
        except OSError:
            pass
        note("leaves %s: %s" % (path, why))

    def key(self, code, on):
        n = max(0, self.held.get(code, 0) + (1 if on else -1))
        self.held[code] = n
        if n == (1 if on else 0):                        # (a key two buttons hold goes up when both let go)
            self.ui.write(EV_KEY, code, 1 if on else 0)
            self.ui.syn()

    def send(self, pad, name, on):
        if on and name not in pad.holding:
            keys = [KEY_EXIT] if name == "start" and "hotkey" in pad.down else self.actions.get(name, [])
            pad.holding[name] = keys
            for k in keys:
                self.key(k, True)
        elif not on:
            for k in pad.holding.pop(name, []):
                self.key(k, False)

    def run(self):
        next_scan = 0.0
        while True:
            now = time.monotonic()
            if now >= next_scan:
                try:
                    self.scan()
                except Exception as e:                   # never let one look stop the controllers
                    note("scan: %r" % e)
                next_scan = now + 0.5
            fds = {pad.dev.fd: path for path, pad in self.pads.items()}
            if not fds:
                time.sleep(0.1)
                continue
            try:
                ready = select.select(list(fds), [], [], 0.1)[0]
            except (OSError, ValueError):
                ready = []
            for fd in ready:
                path = fds[fd]
                pad = self.pads.get(path)
                if pad is None:
                    continue
                try:
                    events = list(pad.dev.read())
                except BlockingIOError:
                    continue
                except OSError:
                    self.drop(path, "unplugged")
                    continue
                changes = [change for ev in events for change in pad.handle(ev)]
                # Batocera may be giving it to evmapy: is it evmapy's by now? (Read, then look: if evmapy did not
                # have it open now, it did not when the press was made, so it does not get the press.)
                if any(on for _, on in changes) and evmapy_configured(path) and pad.node in evmapy_nodes():
                    self.drop(path, "evmapy has it")
                    continue
                for name, on in changes:
                    self.send(pad, name, on)


def start_controllers():
    """The reader for the controllers evmapy does not have; without python-evdev or uinput, the menu works as before."""
    try:
        NewControllers().start()
    except Exception as e:
        note("no controller reader: %r" % e)


# ---------------------------------------------------------------------------------------------- the panel
def addresses():
    """Where browsers find the panel: http://<IP>/ for each IPv4 address. Not the .local name: browsers that get
    its IPv6 address from it cannot use the low-latency stream (WebRTC). The name only when there is no address."""
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, universal_newlines=True).stdout
    ips = [line.split()[3].split("/")[0] for line in out.splitlines() if len(line.split()) > 3]
    return ["http://%s/" % ip for ip in ips] or ["http://%s.local/" % os.uname().nodename.lower()]


def qr_text(url, rows_free):
    """The QR code drawn with the terminal's background colours (so no gaps between lines show through): two
    spaces per module when it fits in rows_free lines, else half blocks (two modules a line: the upper one as the
    character's colour, the lower one as its background). Dark modules black, light ones bright white."""
    import qrcode
    q = qrcode.QRCode(border=2)
    q.add_data(url)
    q.make(fit=True)
    m = q.get_matrix()
    if len(m) <= rows_free:
        return "".join("".join("\x1b[40m  " if dark else "\x1b[107m  " for dark in row) + "\x1b[0m\n" for row in m)
    out = []
    for y in range(0, len(m), 2):
        top, bottom = m[y], m[y + 1] if y + 1 < len(m) else [False] * len(m[y])
        out.append("".join("\x1b[%d;%dm\u2580" % (30 if t else 97, 40 if b else 107) for t, b in zip(top, bottom))
                   + "\x1b[0m\n")
    return "".join(out)


def show_address():
    urls = addresses()
    lines = ["Open the panel in a browser on a phone, tablet or PC in the same network:", ""]
    lines += ["   " + u for u in urls]
    qr = ""
    try:
        rows = shutil.get_terminal_size((80, 24)).lines
        qr = qr_text(urls[0], rows - len(lines) - 7)
    except Exception:                   # no qrcode module: the address alone
        pass
    text = "\n".join(lines) + "\n\n"
    if qr:
        text += "Or scan this with a phone:\n\n" + qr + "\n"
    text += "\nPress a button to go back."
    # (with \r: dialog may leave the terminal without its own newline handling)
    sys.stdout.write("\033[2J\033[H" + text.replace("\r\n", "\n").replace("\n", "\r\n"))
    sys.stdout.flush()
    wait_key()


def run_service(*args):
    p = subprocess.run(["/bin/bash", SERVICE, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    return p.returncode, p.stdout.strip()


def panel_status():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8890/status", timeout=3) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def restart(part):
    title = "Restart"
    if update.running():
        message(title, "An update is running; it restarts the panel itself when it is done.", 8)
        return
    what = {"": "the web panel", "stream": "the video stream"}[part]
    text = "Restart %s?" % what
    st = panel_status()
    if st and st.get("clients"):
        text += "\n\n%d browser(s) are connected right now: they reconnect by themselves." % st["clients"]
    if not confirm(title, text):
        return
    dialog("--title", title, "--infobox", "Restarting...", "5", "40")
    rc, out = run_service("restart", *([part] if part else []))
    message(title, "Done." if rc == 0 else "That did not work:\n\n" + out[-400:], 8 if rc == 0 else 14)


def status():
    rc, out = run_service("status")
    try:
        with open(LOG, errors="replace") as f:
            tail = f.readlines()[-200:]
    except OSError:
        tail = []
    path = "/tmp/retropie-web-status.txt"
    with open(path, "w") as f:
        f.write(out + "\n\nThe log's last lines (%s):\n\n" % LOG + "".join(tail))
    dialog("--title", "How the panel runs", "--exit-label", "Back", "--textbox", path, "0", "0")


# ---------------------------------------------------------------------------------------------- users
def choose_password(title, name):
    """(password, one-time?) or None. Typed: at least 8 characters; one-time: shown once, changed at sign-in."""
    how = menu(title, "Password for %s:" % name, [("type", "Type a password"),
                                                  ("otp", "One-time password (they choose their own at the first sign-in)")])
    if how == "otp":
        return accounts.one_time_password(), True
    if how == "type":
        while True:
            pw = type_text(title, "Password for %s (at least %d characters)" % (name, accounts.PASSWORD_MIN),
                           accounts.PASSWORD_MIN)
            if pw is None:
                return None
            problem = accounts.password_problem(pw)
            if not problem:
                return pw, False
            message(title, problem, 7)
    return None


def tell_password(title, name, pw, one_time):
    if one_time:
        message(title, "One-time password for %s:\n\n        %s\n\nThey choose their own password when they "
                       "first sign in. This one is not shown again." % (name, pw), 12)
    else:
        message(title, "%s can now sign in with the password you typed." % name, 7)


def add_user():
    title = "Add a user"
    while True:
        name = type_text(title, "Name (letters, digits, _ . -)", 1)
        if name is None:
            return
        name = name.strip()
        users = accounts.read()
        if not accounts.USER_RE.fullmatch(name):
            message(title, "Names may use letters, digits and _ . - (at most 32 characters).", 7)
        elif name in users:
            message(title, "There is already a user called %s." % name, 7)
        else:
            break
    role = menu(title, "What may %s do?" % name, [("user", "Regular user: watch and play"),
                                                  ("admin", "Administrator: also the Admin Panel")])
    if not role:
        return
    pw = choose_password(title, name)
    if not pw:
        return
    users = accounts.read()                         # as it is now (the panel may have changed it meanwhile)
    if name in users:
        message(title, "There is already a user called %s." % name, 7)
        return
    users[name] = {"hash": accounts.hash_password(pw[0]), "role": role, "change": pw[1]}
    accounts.write(users)
    tell_password(title, name, *pw)


def edit_user(name):
    title = "User %s" % name
    while True:
        users = accounts.read()
        if name not in users:
            return
        a = users[name]
        other = "user" if a["role"] == "admin" else "admin"
        last = a["role"] == "admin" and accounts.admins(users) == 1
        choice = menu(title, "%s: %s" % (name, ROLE[a["role"]]) + (" (must choose a new password)" if a["change"] else ""),
                      [("role", "Make %s" % ("a regular user" if other == "user" else "an administrator")),
                       ("password", "New password"), ("remove", "Remove this user")])
        if choice is None:
            return
        if choice in ("role", "remove") and last:
            message(title, "That is the last administrator. Make someone else one first.", 7)
            continue
        if choice == "role":
            users[name]["role"] = other
            accounts.write(users)
        elif choice == "password":
            pw = choose_password(title, name)
            if pw:
                users = accounts.read()
                if name in users:
                    users[name].update(hash=accounts.hash_password(pw[0]), change=pw[1])
                    accounts.write(users)
                    tell_password(title, name, *pw)
        elif choice == "remove" and confirm(title, "Remove %s? They are signed out at once." % name):
            users = accounts.read()
            users.pop(name, None)
            accounts.write(users)
            return


def users_menu():
    while True:
        users = accounts.read()
        items = [("+", "Add a user")] + [
            (n, ROLE[a["role"]] + (" (must choose a new password)" if a["change"] else "")) for n, a in users.items()]
        choice = menu("Users", "Who may use the web panel. Pick a user to change or remove it.", items, tags=True)
        if choice is None:
            return
        if choice == "+":
            add_user()
        else:
            edit_user(choice)


# ---------------------------------------------------------------------------------------------- updates
def check_updates():
    """The newest release (update.py), installed here with its install.sh; its progress on the screen."""
    title = "Updates"
    have = update.installed() or "a development version"
    dialog("--title", title, "--infobox", "Checking for a newer version...", "5", "60")
    try:
        release = update.latest()
    except update.UpdateError as e:
        message(title, "%s\n\nAn arcade without internet can be updated from a phone or PC instead: "
                       "Admin Panel > System > Choose ZIP." % e, 12)
        return
    if not update.is_newer(release["tag"], update.installed()):
        message(title, "The web panel is up to date (version %s)." % have, 8)
        return
    if update.running():
        message(title, "An update is already running (started from Admin Panel > System).", 8)
        return
    notes = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", release["notes"]).replace("**", "")
    notes = "\n".join(notes.strip().splitlines()[:10])
    text = "Version %s is available (installed: %s).\n\n%s\n\nUpdate now? It takes a few minutes." % (
        release["tag"], have, notes)
    rows = sum(max(1, -(-len(line) // 64)) for line in text.split("\n"))     # lines after wrapping in a 70-wide box
    if dialog("--title", title, "--yesno", text, str(min(22, rows + 5)), "70")[0] != 0:
        return
    # One bar for the whole update, as on the System page: the download is the first 8%, install.sh's own
    # progress the rest. The clock keeps moving during long steps.
    head = "Updating to %s" % release["tag"]
    t0 = time.time()
    gauge = Gauge(title, head)

    def fetched(done, total):
        size = "%.1f" % (done / 1048576) + (" of %.1f" % (total / 1048576) if total else "")
        gauge.show(8 * done // total if total else 0, "%s\n\nDownloading: %s MB\n\n%s" % (head, size, clock(t0)))
    try:
        folder = update.unpack(update.download(release, progress=fetched))
        update.start(folder)              # the same background job as Admin Panel > System
    except update.UpdateError as e:
        gauge.close()
        message(title, str(e), 10)
        return
    st = follow(gauge, head, t0, 8)
    if st["result"] == 0:
        message(title, "The web panel is updated to %s (%s)." % (update.installed() or release["tag"], clock(t0)), 8)
    else:
        failed(title, st)


def clock(t0):
    return "%d:%02d" % divmod(int(time.time() - t0), 60)


def follow(gauge, head, t0, start=0):
    """Show the running update's progress (from install.sh) on the gauge until it ends; returns its status."""
    gone = 0
    while True:
        st = update.status()
        gauge.show(start + (st["percent"] or 0) * (100 - start) // 100,
                   "%s\n\n%s\n\n%s" % (head, st["doing"] or "Working...", clock(t0)))
        if not st["running"]:
            if st["result"] is not None:
                break
            gone += 1
            if gone > 20:                 # ended without an exit code: something stopped it
                break
        time.sleep(0.5)
    gauge.close()
    return st


def failed(title, st):
    """After an update, put-back or repair that did not end well: what happened, then its last messages."""
    rb = st.get("rolledBack")
    if rb and rb["why"] == "failed":
        text = ("The update did not work out and was undone: %s is back and the panel works as before. Its last "
                "messages come next." % (rb["version"] or "the previous version"))
    else:
        text = "It stopped with an error. Its last messages come next."
    message(title, text, 9)
    dialog("--title", title, "--exit-label", "Back", "--textbox", update.LOG, "22", "76")


def recover(action):
    """Put back the previous version, or install the installed one again; both with progress on the screen."""
    title = "Updates"
    if update.running():
        message(title, "An update is running (started from Admin Panel > System); wait until it is done.", 8)
        return
    if action == "rollback":
        name = update.previous() or "a development version"
        question = "Put back the previous version (%s)? Accounts and settings stay; the panel restarts." % name
        head, done = "Putting back %s" % name, "%s is back." % name
    else:
        name = update.repairable() or "a development version"
        question = "Install %s again? It takes a minute or two. Accounts and settings stay." % name
        head, done = "Repairing %s" % name, "The web panel (%s) is repaired." % name
    if not confirm(title, question):
        return
    t0 = time.time()
    gauge = Gauge(title, head)
    try:
        update.start_rollback() if action == "rollback" else update.start_repair()
    except update.UpdateError as e:
        gauge.close()
        message(title, str(e), 8)
        return
    st = follow(gauge, head, t0)
    if st["result"] == 0:
        message(title, done, 8)
    else:
        failed(title, st)


def recovery_items():
    """Menu entries to undo or redo an update, when there is something to put back or repair."""
    items = []
    prev = update.previous()
    if update.interrupted():
        items.append(("rollback", "The last update was cut off: put back %s" % (prev or "the previous version")))
    elif prev is not None:
        items.append(("rollback", "Put back the previous version (%s)" % (prev or "a development version")))
    have = update.repairable()
    if have is not None:
        items.append(("repair", "Repair: install %s again" % (have or "this version")))
    return items


# ---------------------------------------------------------------------------------------------- main
def main():
    os.environ.setdefault("ESCDELAY", "25")       # Esc (back) acts at once instead of after a second
    if not shutil.which("dialog"):
        sys.exit("dialog is missing")
    start_controllers()
    while True:
        choice = menu("Web Panel", "Play and watch the arcade from a browser. What would you like to do?",
                      [("address", "Show the panel's address (with a QR code)"),
                       ("users", "Users: add, remove, roles, passwords"),
                       ("restart", "Restart the web panel"),
                       ("stream", "Restart the video stream"),
                       ("updates", "Check for updates (installed: %s%s)" % (
                           update.installed() or "development version", ", not finished" if update.interrupted() else "")),
                       *recovery_items(),
                       ("status", "How the panel runs (and its log)")], cancel="Quit")
        if choice is None:
            break
        {"address": show_address, "users": users_menu, "restart": lambda: restart(""),
         "stream": lambda: restart("stream"), "updates": check_updates, "rollback": lambda: recover("rollback"),
         "repair": lambda: recover("repair"), "status": status}[choice]()
    subprocess.run(["clear"])


if __name__ == "__main__":
    main()
