"""Batocera: the web pad in EmulationStation's menus, for arcade_platform.INTERFACE (menu_pad).

On RetroPie the web pad is a virtual joystick (control.py's Pad). On Batocera a joystick that EmulationStation knows
becomes a player: batocera-launch binds it, with three or more controllers snes9x switches P2 to the multitap, and
every plug and unplug pops up a notice on the TV. So here the web pad never exists as a device. Each press goes to
ES's own HTTP API (POST /input through es_api.send_input), which ES feeds into its menus like a key of its keyboard
config. In games nothing goes this way: there the panel drives RetroArch's network pads (P1/P2, and the extra
player's) and network commands, or the players' own controllers in other emulators (game_pad.py), and ES would only
queue the presses and run them in one burst when the game ends. es_api refuses them then, and they are dropped here
without a word.

/input cannot hold anything: ES sends the press and the release together, one step each. Buttons are pressed once
when they go down. A held direction is repeated here, like a held key that speeds up: the first repeat after
REPEAT_DELAY, the next one REPEAT_FIRST seconds later, each further gap REPEAT_SPEEDUP times the one before, down to
REPEAT_FASTEST. That is close to how ES scrolls its lists with a held key of its own, and makes 27 steps in 2 s. ES
takes each press as one step, also at the fastest rate (checked on the system carousel: 27 presses, 27 systems on).

Names: the panel's buttons are ES's names on Batocera; l and r are pageup and pagedown. ES's keyboard config has
nothing for l2, r2, l3 and r3 (and /input takes only its names), so those do nothing in the menus. Which of a and b
chooses is ES's own rule, the same for every controller, its keyboard and /input (es_ok_input): b (the south button),
or a while Batocera's "Switch confirm & cancel buttons in EmulationStation" is on (InvertButtons in es_settings.cfg;
seen on a test VM: with it on, /input a opened a game list and b went back). Which of the web pad's a and b chooses
is each browser's own choice (the Controls page's "Menu buttons", sent with every press as "menus", see MENUS), and
decided in one place, menu_ok_button(), for the presses here, the Controls page's probe (EsHttpPad.does) and the main
page's hint (page_texts). By default A chooses and B goes back whatever the switch says, as on RetroPie, so someone
who also plays on a RetroPie arcade keeps the same habits; a browser can choose Batocera's own buttons instead, which
follow the switch like the arcade's own controllers. Each press goes out with its own browser's choice, so several
browsers can differ at the same time. The arcade's own controllers and games never come here.

control.py calls all of this from its event loop, and es_api blocks: the methods here only note what is held and
hand the sends to one worker thread, which sends them one at a time, in order. A press that could not go out within
PRESS_MAX_AGE (ES hung or restarting) is dropped, never sent late: a late burst would move the menu by itself."""
import collections
import logging
import os
import re
import threading
import time
import xml.etree.ElementTree as ET

import es_api

log = logging.getLogger("arcade-control.es_pad")

# the panel's button names (control.py's BUTTONS) -> ES's /input names, before menu_inputs() decides a and b
BUTTON_INPUTS = {"a": "a", "b": "b", "x": "x", "y": "y", "start": "start", "select": "select",
                 "l": "pageup", "r": "pagedown"}
OTHER = {"a": "b", "b": "a"}   # the button that goes back, for the one that chooses (and the other way round)
# a browser's choice of buttons in ES's menus (the Controls page's "Menu buttons", a press's "menus"): "retropie" A
# chooses and B goes back, as on RetroPie (the default: the user's decision, 2026-12-20); "batocera" Batocera's own
# buttons, as the arcade's own controllers work the menus (b chooses, or a with the switch on)
MENUS = ("retropie", "batocera")
MENUS_DEFAULT = "retropie"
ES_SETTINGS = "/userdata/system/configs/emulationstation/es_settings.cfg"
DIRECTIONS = {"left": ("x", -1), "right": ("x", 1), "up": ("y", -1), "down": ("y", 1)}
AXIS_DIRECTIONS = {(axis, sign): d for d, (axis, sign) in DIRECTIONS.items()}
AXIS_FULL = 32767              # a stick's range, for callers that send raw stick values instead of -1 / 0 / 1
AXIS_ON, AXIS_OFF = 0.5, 0.35  # share of full travel that holds a direction, and below which it lets go again

REPEAT_DELAY = 0.40            # seconds from pressing a direction to its first repeat
REPEAT_FIRST = 0.15            # the first gap between repeats
REPEAT_SPEEDUP = 0.85          # each gap is this times the one before ...
REPEAT_FASTEST = 0.05          # ... down to this (reached after about 1.1 s of holding)
PRESS_MAX_AGE = 0.75           # a press still waiting this long is dropped
MAX_QUEUE = 16                 # presses waiting; past this the oldest go


# ---- which button chooses ----

def es_ok_input(switched):
    """ES's own rule (upstream InputConfig::AssignActionButtons, on Linux): the input that chooses in its menus is b,
    or a with the switch on; the other one goes back. The same for every controller, its keyboard and /input."""
    return "a" if switched else "b"


def menu_choice(menus):
    """A press's "menus" as it came (anything, or None when the page sent none) -> one of MENUS."""
    return menus if isinstance(menus, str) and menus in MENUS else MENUS_DEFAULT


def menu_ok_button(switched, menus=MENUS_DEFAULT):
    """THE decision: the web pad's button that chooses in Batocera's menus (the other of a and b goes back), for a
    browser's choice `menus` (see MENUS): "retropie" a, whatever the switch says; "batocera" the button ES itself
    chooses with, so the web pad follows the switch like the arcade's own controllers. Used for the presses
    (menu_inputs), the Controls page's probe (EsHttpPad.does) and the main page's hint (batocera_platform.page_texts)."""
    return "a" if menu_choice(menus) == "retropie" else es_ok_input(switched)


def menu_inputs(switched, menus=MENUS_DEFAULT):
    """The panel's button names -> ES's /input names, with a and b as menu_ok_button() decides."""
    out = dict(BUTTON_INPUTS)
    pad, es = menu_ok_button(switched, menus), es_ok_input(switched)
    out[pad], out[OTHER[pad]] = es, OTHER[es]
    return out


_settings = (None, False)      # (mtime and size of es_settings.cfg when it was read, its InvertButtons)


def buttons_switched():
    """True while Batocera's "Switch confirm & cancel buttons in EmulationStation" is on (ES saves it in
    es_settings.cfg). The file is read again whenever it changes, so a change made in ES's menu counts from the next
    request or press. Answers at once (a stat; the small file is parsed only after a change): control.py's event loop
    calls this through page_texts(), the pad's worker thread at each press."""
    global _settings
    try:
        st = os.stat(ES_SETTINGS)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return False               # no file: ES's default, off
    seen, value = _settings
    if key != seen:
        value = _invert_buttons(ES_SETTINGS)
        _settings = (key, value)
    return value


def _invert_buttons(path):
    """InvertButtons as ES reads it: pugixml's as_bool (true when the value starts with 1, t, T, y or Y), the last
    one in the file winning. Off when the file cannot be read."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        # ES's own file has one <config> root; older ones had the settings at the top level, which pugixml also reads
        root = ET.fromstring(b"<es>" + re.sub(rb"^\s*<\?xml[^>]*\?>", b"", data) + b"</es>")
    except (OSError, ET.ParseError):
        return False
    value = False
    for node in root.iter("bool"):
        if node.get("name") == "InvertButtons":
            value = (node.get("value") or "")[:1] in ("1", "t", "T", "y", "Y")
    return value


class _Repeat:
    """The direction that repeats, and when."""
    __slots__ = ("direction", "due", "gap")

    def __init__(self, direction, now):
        self.direction, self.due, self.gap = direction, now + REPEAT_DELAY, REPEAT_FIRST


class EsHttpPad:
    """The web pad in ES's menus, with the interface control.py uses of its Pad: clients, ui, connect(),
    disconnect(), button(name, down), axis(name, value), release_all(), suppress(on); and, as takes_menus says,
    button(name, down, menus) and does(name, menus) with a browser's choice of menu buttons."""

    # the panel buttons that do something in ES's menus here (control.py's probe can tell the others apart)
    buttons = tuple(BUTTON_INPUTS)
    # True: control.py hands button() each press's "menus" (a browser's choice of menu buttons, see MENUS) when the
    # press has one, and asks does() for the Controls page's probe. control.py's own Pad (RetroPie) has neither.
    takes_menus = True
    # False: during a game this pad reaches nothing (RetroPie's Pad is then an extra controller in the game), so the
    # Controls page's probe can say "not used" instead of "an extra controller in the game" for a player that has no
    # way into the game (game_pad.py: the extra player in emulators that are not RetroArch)
    extra = False

    def __init__(self, send=None):
        self.clients = 0
        self.suppressed = False
        self.sent = 0                      # presses ES took, for the log and tests
        self.dropped = 0                   # presses not sent: refused (a game runs), failed or too old
        self._send = send or es_api.send_input
        self._cond = threading.Condition()
        # (panel button or direction, time.monotonic() when pressed, its _Repeat, the browser's choice of menu buttons)
        self._queue = collections.deque()
        self._held = []                    # directions held down, oldest first
        self._axes = {"x": 0, "y": 0}      # the direction each axis holds: -1, 0 or 1
        self._repeat = None                # the _Repeat of the newest held direction, while it repeats
        self._thread = None
        self._trouble = None               # the kind of failure already logged, until a press goes through again

    @property
    def ui(self):
        """Truthy while a browser uses the pad (control.py's /status shows it as "pad"). There is no device."""
        return "es-input" if self.clients and not self.suppressed else None

    # ---- what control.py calls (from its event loop: none of these wait for ES) ----

    def connect(self):
        self.clients += 1

    def disconnect(self):
        self.clients = max(0, self.clients - 1)
        if self.clients == 0:
            self.release_all()

    def suppress(self, on):
        """Pause sending, as Pad keeps away while the Takeover copies stand in for the encoders."""
        self.suppressed = bool(on)
        if on:
            self.release_all()

    def release_all(self):
        """Stop every repeat and drop the presses not sent yet (a game starts or ends, the player changes, the last
        browser left)."""
        with self._cond:
            self._held.clear()
            self._axes = {"x": 0, "y": 0}
            self._repeat = None
            self.dropped += len(self._queue)
            self._queue.clear()
            self._cond.notify()

    def button(self, name, down, menus=None):
        """menus: the choice of menu buttons of the browser that pressed (MENUS; None or anything else: the
        default)."""
        if name in DIRECTIONS:             # a D-pad that comes as buttons
            self._direction(name, bool(down))
        elif down and not self.suppressed and name in BUTTON_INPUTS:
            with self._cond:
                # turned into ES's name when it is sent (_deliver), with the switch as it is then
                self._push(name, None, menu_choice(menus))

    def does(self, name, menus=None):
        """What a press of the panel's button `name` does in ES's menus, for the Controls page's probe: "choose" or
        "back" for a and b (with that browser's choice of menu buttons and the switch as it is now), else None."""
        if name not in OTHER:
            return None
        return "choose" if name == menu_ok_button(buttons_switched(), menus) else "back"

    def axis(self, name, value):
        """A D-pad axis: -1, 0 or 1 (x: left / right, y: up / down). Stick values (up to +-32767) and fractions
        hold a direction past AXIS_ON of their travel, and let it go again below AXIS_OFF."""
        if name not in self._axes:
            return
        try:
            v = float(value)
        except (TypeError, ValueError):
            return
        if v != v:                         # NaN
            return
        if abs(v) > 1:
            v = max(-1.0, min(1.0, v / AXIS_FULL))
        was = self._axes[name]
        if was and v * was >= AXIS_OFF:
            now = was                      # still held on the same side
        elif v >= AXIS_ON:
            now = 1
        elif v <= -AXIS_ON:
            now = -1
        else:
            now = 0
        if now == was:
            return
        self._axes[name] = now
        if was:
            self._direction(AXIS_DIRECTIONS[(name, was)], False)
        if now:
            self._direction(AXIS_DIRECTIONS[(name, now)], True)

    # ---- inside ----

    def _direction(self, d, down):
        with self._cond:
            now = time.monotonic()
            if down:
                if d in self._held or self.suppressed:
                    return
                self._held.append(d)
                # the newest direction repeats, as on a keyboard: one pressed while another is held takes over
                self._repeat = _Repeat(d, now)
                self._push(d, self._repeat)
            else:
                if d not in self._held:
                    return
                self._held.remove(d)
                if self._repeat is not None and self._repeat.direction == d:
                    # rolling over a D-pad (down, down-right, right): the one still held goes on, after the delay
                    self._repeat = _Repeat(self._held[-1], now) if self._held else None
            self._cond.notify()

    def _push(self, name, repeat, menus=MENUS_DEFAULT):
        """Queue one press (the caller holds self._cond)."""
        self._queue.append((name, time.monotonic(), repeat, menus))
        while len(self._queue) > MAX_QUEUE:
            self._queue.popleft()
            self.dropped += 1
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="es-pad", daemon=True)
            self._thread.start()
        self._cond.notify()

    def _next(self):
        """Wait for the next press to send: (panel button or direction, its _Repeat, True for a repeat, the choice
        of menu buttons it was pressed with)."""
        with self._cond:
            while True:
                now = time.monotonic()
                while self._queue:
                    name, pressed, repeat, menus = self._queue.popleft()
                    if now - pressed <= PRESS_MAX_AGE:
                        return name, repeat, False, menus
                    self.dropped += 1
                rep = self._repeat
                if rep is not None and rep.due <= now:
                    return rep.direction, rep, True, MENUS_DEFAULT
                self._cond.wait(None if rep is None else rep.due - now)

    def _run(self):
        while True:
            name, rep, is_repeat, menus = self._next()
            ok = self._deliver(name, menus)
            # the counters and the queue change under the lock: release_all() and _push() touch them from
            # control.py's event loop thread
            with self._cond:
                if rep is not None and rep is self._repeat:
                    if not ok:
                        # refused or failed (a game runs, ES is away): no repeat until the direction is pressed
                        # again, so a direction held into a game does not ask ES twenty times a second
                        self._repeat = None
                    elif is_repeat:
                        # no catching up after a slow send: never a burst
                        rep.due = max(rep.due + rep.gap, time.monotonic())
                        rep.gap = max(REPEAT_FASTEST, rep.gap * REPEAT_SPEEDUP)
                if ok:
                    self.sent += 1
                else:
                    # this press, and the waiting ones: the same answer would come for each of them
                    self.dropped += 1 + len(self._queue)
                    self._queue.clear()

    def _deliver(self, name, menus=MENUS_DEFAULT):
        """Send one press: True if ES took it. Refusals and failures are logged here, never raised. A button gets
        its ES name here, as the switch is now and as the browser that pressed chose (directions have the same names
        in ES)."""
        try:
            if name in BUTTON_INPUTS:
                name = menu_inputs(buttons_switched(), menus)[name]
            self._send(name)
        except es_api.GameRunning:
            return False                   # in games the web pad goes to RetroArch, not here
        except es_api.EsDown as e:
            self._complain("down", e)
        except es_api.EsError as e:
            self._complain("error", e)
        except Exception:                  # never let the worker die: the next press starts it again anyway
            log.exception("web pad: sending %r to EmulationStation failed", name)
        else:
            if self._trouble:
                log.info("web pad: EmulationStation takes presses again")
                self._trouble = None
            return True
        return False

    def _complain(self, kind, err):
        if self._trouble != kind:          # once per outage, not once per press
            log.warning("web pad: a press did not reach EmulationStation: %s", err)
            self._trouble = kind


def menu_pad():
    return EsHttpPad()
