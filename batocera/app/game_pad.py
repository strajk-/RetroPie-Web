"""Batocera: where the web pad's players go in a game, for arcade_platform.INTERFACE (game_input).

control.py sends the web pad's players 1 and 2 to RetroArch's network pads in games, as on RetroPie. Two things are
done differently here, because a controller that is not one of EmulationStation's players reaches nothing in a
Batocera game (checked on Batocera 44):
- RetroArch: at every start batocera-launch removes every input_playerN_* line from RetroArch's config and writes binds
  only for the players EmulationStation (ES) gave a controller to, with RetroArch's autoconfig off. A controller
  plugged in during the game gets a RetroArch port of its own, but no binds: none of its buttons does anything. One
  plugged in before the game would be an ES player, with "connected" notices in the menus, which the web pad must not
  cause (es_pad.py). So on RetroPie the extra player is the panel's virtual controller, which RetroArch takes as the
  next free player; here it is RetroArch's network pad of the next free player: the first one ES gave no controller
  to (player 3 with two encoders), as long as that is one of the NET_USERS network pads the installer turns on.
- Emulators that are not RetroArch (SDLPoP, N64 on the PC version, ...) read no network pad, and they use only the
  controllers ES gave players 1, 2... (SDLPoP gets joynum=<player 1's index>; the others their config files). So
  there the web pad's player N presses the buttons of player N's own controller instead: each press is written into
  that controller's device file (an evdev write, which the kernel hands to every program reading the controller as if
  it came from it). The emulator, and Batocera's hotkeys (evmapy reads player 1's controller, without grabbing it),
  see it as a press on that controller, once. Which event is which button comes from the controller's entry in ES's
  input config, found as batocera-launch finds it (/tmp/es_input_players.cfg, then the user's and Batocera's
  es_input.cfg; by GUID and name, then GUID, then name). A player with no controller in that game gets nothing, and
  neither does the extra player. Button combinations are never involved: they are for RetroArch games only.
The players' controllers are on the launcher's command line: -pNguid, -pNname, -pNdevicepath.

control.py makes one GameInput at each game start (game_input(), which only makes the object) and calls its
settle() in a worker thread every second until settled is True: until then the emulator is not known, and the web
pad goes to the network pads as before. The other methods run on control.py's event loop: they only write to files
opened in settle()."""
import logging
import xml.etree.ElementTree as ET

import bat_games

log = logging.getLogger("arcade-control")

NET_USERS = 8                   # network pads the installer turns on: network_remote_enable_user_p1 .. p8
MAX_PLAYERS = 8                 # the most players ES gives controllers to (-p1... -p8...)
ES_INPUTS = ("/tmp/es_input_players.cfg",                                # what ES used for this launch
             "/userdata/system/configs/emulationstation/es_input.cfg",
             "/usr/share/emulationstation/es_input.cfg")
DECIDE_AFTER = 2.5              # seconds the launcher's program has run with no RetroArch below it: another emulator

EV_SYN, EV_KEY, EV_ABS, SYN_REPORT = 0, 1, 3, 0
BTN_JOYSTICK, KEY_MAX, ABS_MAX = 0x120, 0x2ff, 0x3f
ABS_HAT0X, ABS_HAT3Y = 0x10, 0x17
STICK_FULL = 32767              # the web pad's analog sticks: -32767..32767

# the panel's button names -> ES's input names on Batocera (es_pad.py uses the same)
ES_BUTTONS = {"a": "a", "b": "b", "x": "x", "y": "y", "start": "start", "select": "select",
              "l": "pageup", "r": "pagedown", "l2": "l2", "r2": "r2", "l3": "l3", "r3": "r3"}
DIRECTIONS = {"left": ("x", -1), "right": ("x", 1), "up": ("y", -1), "down": ("y", 1)}
HAT_BITS = {"up": 1, "right": 2, "down": 4, "left": 8}
# an analog stick: ES's input for its left and its up side; also the D-pad of a controller that has none
STICKS = {0: ("joystick1left", "joystick1up"), 1: ("joystick2left", "joystick2up")}


def _players(argv):
    """{N: {"guid", "name", "path"}}: the players ES gave a controller to, from the launcher's arguments."""
    out = {}
    for n in range(1, MAX_PLAYERS + 1):
        names = ("-p%dguid" % n, "-p%dname" % n, "-p%ddevicepath" % n)
        a = bat_games._args(argv, names)
        if a.get(names[2]):
            out[n] = {"guid": a.get(names[0], ""), "name": a.get(names[1], ""), "path": a[names[2]]}
    return out


def _config(name, guid, paths=ES_INPUTS):
    """The controller's inputs as batocera-launch finds its entry: {ES input name: (type, id, value, code or None)},
    or None when no file has one."""
    roots = []
    for path in paths:
        try:
            roots.append(ET.parse(path).getroot())
        except (OSError, ET.ParseError):
            continue
    for test in (lambda c: c.get("deviceGUID") == guid and c.get("deviceName") == name,
                 lambda c: c.get("deviceGUID") == guid,
                 lambda c: c.get("deviceName") == name):
        for root in roots:
            for cfg in root.findall("inputConfig"):
                if test(cfg):
                    return _inputs(cfg)
    return None


def _inputs(cfg):
    out = {}
    for i in cfg.findall("input"):
        try:
            code = i.get("code")
            out[i.get("name")] = (i.get("type"), int(i.get("id")), int(i.get("value")),
                                  int(code) if code not in (None, "") else None)
        except (TypeError, ValueError):
            continue
    return out


class _Controller:
    """One player's controller in a game: the web pad's buttons, D-pad and sticks as this controller's own events,
    written into its device file. Like control.py's Pad: what is held decides the state, and only changes are
    written."""

    def __init__(self, player, path, inputs, device=None):
        if device is None:
            from evdev import InputDevice              # (the panel's python-evdev; opened read-write)
            device = InputDevice(path)
        self.player, self.path, self.dev = player, path, device
        caps = device.capabilities(absinfo=True)
        self.keys = set(caps.get(EV_KEY, []))
        self.absinfo = dict(caps.get(EV_ABS, []))
        # SDL's numbering, for entries without code= (ES numbers buttons and axes as SDL does)
        self.sdl_keys = ([c for c in range(BTN_JOYSTICK, KEY_MAX) if c in self.keys]
                         + [c for c in range(0, BTN_JOYSTICK) if c in self.keys])
        self.sdl_axes = [c for c in range(0, ABS_MAX) if c in self.absinfo and not ABS_HAT0X <= c <= ABS_HAT3Y]
        self.parts = {}            # panel button or direction -> [(type, code, value while held)]
        for name, es in ES_BUTTONS.items():
            out = self._event(inputs.get(es))
            if out:
                self.parts[name] = [out]
        for d, (axis, sign) in DIRECTIONS.items():
            out = self._event(inputs.get(d))
            if not out:            # no D-pad of its own (or none ES knows): the left stick
                out = self._stick_end(inputs.get(STICKS[0][0 if axis == "x" else 1]), sign)
            if out:
                self.parts[d] = [out]
        self.sticks = {}           # web pad stick -> ((code, sign) for x, (code, sign) for y): sign of its left / up
        for s, (left, up) in STICKS.items():
            x, y = self._axis(inputs.get(left)), self._axis(inputs.get(up))
            if x and y:
                self.sticks[s] = (x, y)
        self.rest = {}             # abs code -> its value at rest
        for code, info in self.absinfo.items():
            if ABS_HAT0X <= code <= ABS_HAT3Y:
                self.rest[code] = 0
            elif self._trigger(code, inputs) and info.value <= info.min + (info.max - info.min) // 10:
                self.rest[code] = info.min           # a trigger: at rest at one end
            else:                                    # a stick: where it is now, if that is near the centre
                centre = 0 if info.min < 0 < info.max else (info.min + info.max + 1) // 2
                near = abs(info.value - centre) <= max(info.flat, (info.max - info.min) // 10)
                self.rest[code] = info.value if near else centre
        self.held = set()
        self.stick_pos = {}        # web pad stick -> (x, y)
        self.sent = {}             # (type, code) -> value last written
        self.dead = False

    # ---- the mapping ----
    def _key(self, inp):
        _, idx, _, code = inp
        if code is not None and code in self.keys:
            return code
        return self.sdl_keys[idx] if 0 <= idx < len(self.sdl_keys) else None

    def _abs(self, inp):
        _, idx, _, code = inp
        if code is not None and code in self.absinfo and not ABS_HAT0X <= code <= ABS_HAT3Y:
            return code
        return self.sdl_axes[idx] if 0 <= idx < len(self.sdl_axes) else None

    def _end(self, code, sign):
        info = self.absinfo[code]
        return info.max if sign > 0 else info.min

    def _event(self, inp):
        """(type, code, value while pressed) for an ES input, or None when this controller cannot send it."""
        if not inp:
            return None
        kind, idx, value = inp[0], inp[1], inp[2]
        if kind == "button":
            code = self._key(inp)
            return (EV_KEY, code, 1) if code is not None else None
        if kind == "axis":
            code = self._abs(inp)
            return (EV_ABS, code, self._end(code, value)) if code is not None and value else None
        if kind == "hat" and 0 <= idx <= 3:
            bits = [d for d, b in HAT_BITS.items() if value == b]
            if not bits:
                return None
            d = bits[0]
            code = ABS_HAT0X + 2 * idx + (1 if d in ("up", "down") else 0)
            if code not in self.absinfo:
                return None
            return (EV_ABS, code, -1 if d in ("up", "left") else 1)
        return None                                    # keys of a keyboard: not this way

    def _axis(self, inp):
        """(code, sign of the stick's left / up side) of a stick input, or None."""
        if not inp or inp[0] != "axis" or not inp[2]:
            return None
        code = self._abs(inp)
        return (code, 1 if inp[2] > 0 else -1) if code is not None else None

    def _stick_end(self, inp, sign):
        """A direction on the left stick: its left / up input, pushed all the way (sign -1) or the other way (1)."""
        ax = self._axis(inp)
        if not ax:
            return None
        code, side = ax
        return (EV_ABS, code, self._end(code, side if sign < 0 else -side))

    def _trigger(self, code, inputs):
        """True when ES uses this axis only as buttons (an analog L2 / R2), not as a stick."""
        uses = [n for n, i in inputs.items() if i[0] == "axis" and self._abs(i) == code]
        return bool(uses) and all(not n.startswith("joystick") and n not in DIRECTIONS for n in uses)

    def knows(self, kind, what):
        if kind == "btn":
            return what in self.parts and what in ES_BUTTONS
        if kind == "axis":
            return any(d in self.parts for d, (a, _) in DIRECTIONS.items() if a == what)
        if kind == "stick":
            try:
                return int(what) in self.sticks
            except (TypeError, ValueError):
                return False
        return False

    # ---- what the web pad does ----
    def button(self, name, down):
        if name in self.parts:
            (self.held.add if down else self.held.discard)(name)
            self._write()

    def axis(self, name, value):
        """A D-pad axis: -1, 0 or 1 (x: left / right, y: up / down)."""
        if value not in (-1, 0, 1):
            return
        for d, (axis, v) in DIRECTIONS.items():
            if axis == name:
                (self.held.add if value == v and d in self.parts else self.held.discard)(d)
        self._write()

    def stick(self, s, x, y):
        if s in self.sticks:
            self.stick_pos[s] = (x, y)
            self._write()

    def release_all(self):
        self.held.clear()
        self.stick_pos.clear()
        self._write()

    def close(self):
        self.release_all()
        try:
            self.dev.close()
        except OSError:
            pass

    def _stick_value(self, code, side, v):
        """Where a stick axis is for the web pad's value v (-STICK_FULL..STICK_FULL, negative = left / up)."""
        info, rest = self.absinfo[code], self.rest[code]
        f = max(-1.0, min(1.0, v / STICK_FULL)) * -side          # towards max when the left / up side is min
        span = (info.max - rest) if f > 0 else (rest - info.min)
        return int(round(rest + f * span))

    def _write(self):
        if self.dead:
            return
        state = {}
        for s, (x, y) in self.stick_pos.items():
            (cx, sx), (cy, sy) = self.sticks[s]
            state[(EV_ABS, cx)] = self._stick_value(cx, sx, x)
            state[(EV_ABS, cy)] = self._stick_value(cy, sy, y)
        hats = {}
        for part in self.held:
            for kind, code, value in self.parts.get(part, ()):
                if kind == EV_ABS and ABS_HAT0X <= code <= ABS_HAT3Y:
                    hats[code] = hats.get(code, 0) + value
                else:
                    state[(kind, code)] = value                 # a held direction wins over the stick there
        for code, v in hats.items():
            state[(EV_ABS, code)] = max(-1, min(1, v))          # left + right held together: centre
        writes = []
        for key in sorted(set(self.sent) | set(state)):
            rest = 0 if key[0] == EV_KEY else self.rest.get(key[1], 0)
            value = state.get(key, rest)
            if self.sent.get(key, rest) != value:          # (what was never written is where the controller rests)
                writes.append((key, value))
        if not writes:
            return
        try:
            for (kind, code), value in writes:
                self.dev.write(kind, code, value)
                self.sent[(kind, code)] = value
            self.dev.write(EV_SYN, SYN_REPORT, 0)
        except OSError as e:
            self.dead = True
            log.warning("web pad: player %d's controller (%s) takes no presses any more: %s", self.player, self.path, e)


class GameInput:
    """The running game, as control.py routes the web pad by it (see arcade_platform: game_input)."""

    def __init__(self):
        self.settled = False       # True once the emulator is known (or the game is over)
        self.netpad = True         # False: the game reads no network pad (an emulator that is not RetroArch)
        self.extra = None          # RetroArch's network pad the extra player drives in this game, or None
        self._players = {}         # web pad player (1, 2) -> _Controller, in a game that reads no network pad

    # ---- in a worker thread ----
    def settle(self):
        """Look at the game: RetroArch (the extra player gets the next free network pad), another emulator once it
        has run DECIDE_AFTER seconds (players 1 and 2 press their own controllers' buttons), or not known yet."""
        if self.settled:
            return
        procs = bat_games._procs()
        launcher = bat_games._launcher(procs)
        if launcher is None:
            self.settled = True                        # the game is over (control.py makes a new one for the next)
            return
        if bat_games._stopping(procs, launcher):
            self.settled = True
            return
        players = _players(bat_games._cmdline(launcher))
        if any(procs[p][0] == "retroarch" for p in bat_games._descendants(procs, launcher)):
            self.extra = next((n for n in range(1, NET_USERS + 1) if n not in players), None)
            self.settled = True
            if self.extra is None:
                log.info("web pad: no free player for the extra player in this game (%d controllers)", len(players))
            else:
                log.info("web pad: the extra player is player %d in this game (RetroArch's network pad)", self.extra)
            return
        prog = bat_games._program(procs, launcher)
        if prog is None or bat_games._age(procs[prog][2]) < DECIDE_AFTER:
            return                                     # not started yet, or too new to tell
        opened = {}
        for n in (1, 2):
            p = players.get(n)
            if not p:
                continue
            inputs = _config(p["name"], p["guid"])
            if not inputs:
                log.warning("web pad: no EmulationStation config for player %d's controller %r", n, p["name"])
                continue
            try:
                opened[n] = _Controller(n, p["path"], inputs)
            except (OSError, ImportError) as e:
                log.warning("web pad: cannot use player %d's controller %s: %s", n, p["path"], e)
        self._players = opened
        self.netpad = False
        self.settled = True
        log.info("web pad in %s (not RetroArch): %s", procs[prog][0],
                 "players %s press the buttons of their own controllers" % " and ".join(map(str, sorted(opened)))
                 if opened else "no player of the web pad has a controller to press")

    # ---- on control.py's event loop ----
    def takes(self, player):
        """True when presses of this web pad player go into its own controller (control.py routes them here)."""
        return not self.netpad and player in self._players

    def knows(self, player, kind, what):
        c = self._players.get(player)
        return bool(c) and c.knows(kind, what)

    def button(self, player, name, down):
        c = self._players.get(player)
        if c:
            c.button(name, down)

    def axis(self, player, name, value):
        c = self._players.get(player)
        if c:
            c.axis(name, value)

    def stick(self, player, s, x, y):
        c = self._players.get(player)
        if c:
            c.stick(s, x, y)

    def release_all(self):
        for c in list(self._players.values()):
            c.release_all()

    def close(self):
        """The game ended: let go of everything held and close the controllers."""
        players, self._players = self._players, {}
        for c in players.values():
            c.close()


def game_input():
    return GameInput()

