#!/usr/bin/env python3
"""Checks the web pad in games on Batocera without a game or a controller (runs anywhere, Windows too):
  - batocera/app/game_pad.py: each player's controller entry found as batocera-launch finds it, and the web pad's
    buttons, D-pad and sticks turned into that controller's own events (fake devices: the test VM's encoder, whose
    ES entry names a hat it does not have, and an Xbox-style pad whose entry has no code=), releases, a controller
    that is gone;
  - game_pad.GameInput.settle on made-up processes: the extra player's pad in RetroArch, players 1 and 2 taken as
    the game opens their controllers, a controller the game never opens left out;
  - control.py's routing with a platform game_input: the extra player on RetroArch's network pad of player 3, players
    1 and 2 into their own controllers in an emulator that is not RetroArch, the Controls page's probe answers; what
    is let go when the game's routing changes, a settle() that raises, the panel's stop;
  - each browser's menu buttons (the Controls page's "Menu buttons", a press's "menus"): es_pad's one decision for
    every state of Batocera's switch and every value a page can send, what EsHttpPad sends ES and does() answers;
    control.py with a menu pad that takes them (Batocera) passes a press's choice with the press only, and its probe
    says what A and B do in the menus only; with RetroPie's pad the field changes nothing;
  - with --against OLD_CONTROL_PY: with no game_input (RetroPie) the RetroArch class, the routing and the probe answers
    send the same packets, make the same calls and give the same answers as that older control.py, for random
    message sequences, some of them with "menus" (e.g. git show REV:pi/opt/arcade-panel/control.py > old.py).

usage: game_pad_check.py [--against OLD_CONTROL_PY]
Exit code 1 when a check fails."""
import argparse
import asyncio
import collections
import json
import logging
import os
import random
import socket
import struct
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path[:0] = [os.path.join(REPO, "batocera", "app"), os.path.join(REPO, "pi", "opt", "arcade-panel")]
import es_pad as E  # noqa: E402
import game_pad as G  # noqa: E402

logging.basicConfig(level=logging.CRITICAL)
AbsInfo = collections.namedtuple("AbsInfo", "value min max fuzz flat resolution")
failures = []

ES_PLAYERS = """<?xml version="1.0"?>
<inputList>
  <inputConfig type="joystick" deviceName="DragonRise Inc.   Generic   USB  Joystick  " deviceGUID="03000000790000000600000010010000">
    <input name="a" type="button" id="1" value="1" code="289" /><input name="b" type="button" id="2" value="1" code="290" />
    <input name="down" type="hat" id="0" value="4" code="16" /><input name="hotkey" type="button" id="10" value="1" code="298" />
    <input name="joystick1left" type="axis" id="0" value="-1" code="0" /><input name="joystick1up" type="axis" id="1" value="-1" code="1" />
    <input name="joystick2left" type="axis" id="3" value="-1" code="3" /><input name="joystick2up" type="axis" id="4" value="-1" code="5" />
    <input name="l2" type="button" id="6" value="1" code="294" /><input name="l3" type="button" id="10" value="1" code="298" />
    <input name="left" type="hat" id="0" value="8" code="16" /><input name="pagedown" type="button" id="5" value="1" code="293" />
    <input name="pageup" type="button" id="4" value="1" code="292" /><input name="r2" type="button" id="7" value="1" code="295" />
    <input name="r3" type="button" id="11" value="1" code="299" /><input name="right" type="hat" id="0" value="2" code="16" />
    <input name="select" type="button" id="8" value="1" code="296" /><input name="start" type="button" id="9" value="1" code="297" />
    <input name="up" type="hat" id="0" value="1" code="16" /><input name="x" type="button" id="0" value="1" code="288" />
    <input name="y" type="button" id="3" value="1" code="291" />
  </inputConfig>
  <inputConfig type="joystick" deviceName="Microsoft X-Box 360 pad" deviceGUID="030000005e0400008e02000014010000">
    <input name="a" type="button" id="1" value="1" /><input name="b" type="button" id="0" value="1" />
    <input name="x" type="button" id="2" value="1" /><input name="y" type="button" id="3" value="1" />
    <input name="pageup" type="button" id="4" value="1" /><input name="pagedown" type="button" id="5" value="1" />
    <input name="select" type="button" id="6" value="1" /><input name="start" type="button" id="7" value="1" />
    <input name="hotkey" type="button" id="8" value="1" /><input name="l3" type="button" id="9" value="1" />
    <input name="r3" type="button" id="10" value="1" /><input name="l2" type="axis" id="2" value="1" />
    <input name="r2" type="axis" id="5" value="1" /><input name="up" type="hat" id="0" value="1" />
    <input name="right" type="hat" id="0" value="2" /><input name="down" type="hat" id="0" value="4" />
    <input name="left" type="hat" id="0" value="8" /><input name="joystick1left" type="axis" id="0" value="-1" />
    <input name="joystick1up" type="axis" id="1" value="-1" /><input name="joystick2left" type="axis" id="3" value="-1" />
    <input name="joystick2up" type="axis" id="4" value="-1" />
  </inputConfig>
</inputList>
"""
ENC = ("DragonRise Inc.   Generic   USB  Joystick  ", "03000000790000000600000010010000")
XBOX = ("Microsoft X-Box 360 pad", "030000005e0400008e02000014010000")
SYN = (0, 0, 0)


def check(what, got, want):
    ok = got == want
    print(("ok    " if ok else "FAIL  ") + what + ("" if ok else "  got %r, want %r" % (got, want)))
    if not ok:
        failures.append(what)


class Dev:
    """A controller's device file: what game_pad reads of it, and what it writes into it."""

    def __init__(self, keys, absinfo):
        self.caps, self.log, self.closed = {1: keys, 3: list(absinfo.items())}, [], False

    def capabilities(self, absinfo=True):
        return self.caps

    def write(self, t, c, v):
        self.log.append((t, c, v))

    def close(self):
        self.closed = True

    def take(self):
        out, self.log = self.log, []
        return out


class Gone(Dev):
    def write(self, t, c, v):
        raise OSError(19, "No such device")


def encoder():
    c = AbsInfo(127, 0, 255, 0, 15, 0)
    return Dev(list(range(288, 300)), {0: c, 1: c, 2: c, 3: c, 4: c})


def check_game_pad(cfg):
    enc_in = G._config(*ENC, paths=(cfg,))
    check("entry by GUID and name", enc_in["start"], ("button", 9, 1, 297))
    check("entry by name alone", G._config(XBOX[0], "other", paths=(cfg,))["l2"], ("axis", 2, 1, None))
    check("no entry", G._config("nobody", "none", paths=(cfg,)), None)
    d = encoder()
    p = G._Controller(1, "/dev/input/event6", enc_in, device=d)
    p.button("start", True)
    check("start pressed: its code", d.take(), [(1, 297, 1), SYN])
    p.button("start", False)
    check("start let go", d.take(), [(1, 297, 0), SYN])
    p.button("b", True)
    p.button("b", False)
    check("the panel's b is ES's b (the south button)", d.take(), [(1, 290, 1), SYN, (1, 290, 0), SYN])
    p.button("l", True)
    check("l is ES's pageup", d.take(), [(1, 292, 1), SYN])
    p.button("l", False)
    d.take()
    p.axis("x", 1)
    check("right: no hat on it, so the stick", d.take(), [(3, 0, 255), SYN])
    p.axis("x", -1)
    check("left", d.take(), [(3, 0, 0), SYN])
    p.axis("x", 0)
    check("back where the stick rested", d.take(), [(3, 0, 127), SYN])
    p.axis("y", -1)
    check("up", d.take(), [(3, 1, 0), SYN])
    p.release_all()
    check("release_all", d.take(), [(3, 1, 127), SYN])
    p.stick(0, 32767, -32767)
    check("left stick right and up", d.take(), [(3, 0, 255), (3, 1, 0), SYN])
    p.stick(0, 0, 0)
    check("left stick centred", d.take(), [(3, 0, 127), (3, 1, 127), SYN])
    p.stick(1, -16384, 0)
    check("right stick half left (RX; its up is SDL axis 4 = RY)", d.take(), [(3, 3, 63), SYN])
    check("knows b, the D-pad and both sticks", (p.knows("btn", "b"), p.knows("axis", "x"), p.knows("stick", 1)),
          (True, True, True))
    check("a direction is no button", p.knows("btn", "up"), False)
    p.button("start", True)
    d.take()
    p.close()
    check("close lets go of everything", d.take(), [(1, 297, 0), (3, 3, 127), SYN])
    check("closed", d.closed, True)

    st, tr, hat = AbsInfo(0, -32768, 32767, 16, 128, 0), AbsInfo(0, 0, 255, 0, 0, 0), AbsInfo(0, -1, 1, 0, 0, 0)
    xd = Dev([304, 305, 307, 308, 310, 311, 314, 315, 316, 317, 318],
             {0: st, 1: st, 2: tr, 3: st, 4: st, 5: tr, 16: hat, 17: hat})
    x = G._Controller(2, "/dev/input/event9", G._config(*XBOX, paths=(cfg,)), device=xd)
    x.button("b", True)
    check("no code=: SDL's button 0 is BTN_A", xd.take(), [(1, 304, 1), SYN])
    x.button("b", False)
    x.button("start", True)
    xd.take()
    x.button("start", False)
    check("SDL's button 7 is BTN_START", xd.take(), [(1, 315, 0), SYN])
    x.axis("y", -1)
    check("up on the hat", xd.take(), [(3, 17, -1), SYN])
    x.axis("x", 1)
    check("and right", xd.take(), [(3, 16, 1), SYN])
    x.axis("x", 0)
    x.axis("y", 0)
    xd.take()
    x.button("l2", True)
    check("L2 is a trigger axis: all the way", xd.take(), [(3, 2, 255), SYN])
    x.button("l2", False)
    check("and back to its rest at 0", xd.take(), [(3, 2, 0), SYN])
    x.stick(0, -32767, 0)
    check("left stick left", xd.take(), [(3, 0, -32768), SYN])

    g = G._Controller(1, "/dev/input/event6", enc_in, device=Gone(list(range(288, 300)), dict(encoder().caps[3])))
    g.button("a", True)
    check("a controller that is gone: no more writes, no exception", g.dead, True)

    argv = ["/usr/bin/python", "/usr/bin/batocera-launch", "-p1index", "0", "-p1guid", ENC[1], "-p1name", ENC[0],
            "-p1devicepath", "/dev/input/event6", "-p2index", "1", "-p2guid", ENC[1], "-p2name", ENC[0],
            "-p2devicepath", "/dev/input/event7", "-system", "sdlpop", "-rom", "/userdata/roms/sdlpop/sdlpop.sdlpop"]
    players = G._players(argv)
    check("players from the launcher's arguments", sorted(players), [1, 2])
    check("names keep their spaces", players[1]["name"], ENC[0])
    gi = G.GameInput()
    gi._players, gi.netpad = {1: p}, False
    check("an emulator that is not RetroArch: takes player 1 only", (gi.takes(0), gi.takes(1), gi.takes(2)),
          (False, True, False))
    gi.netpad = True
    check("RetroArch: takes nobody", gi.takes(1), False)
    check_settle(cfg, argv)


def check_settle(cfg, argv):
    """GameInput.settle on a made-up process list: RetroArch, or another emulator that opens its controllers."""
    B = G.bat_games
    saved = [(B, n, getattr(B, n)) for n in ("_procs", "_launcher", "_stopping", "_cmdline", "_descendants",
                                            "_program", "_age")]
    saved += [(G, n, getattr(G, n)) for n in ("_reading", "_nodes", "_Controller", "_config")]
    real_controller, real_config = G._Controller, G._config
    st = {"age": 1.0, "reading": set(), "kids": [200], "comm": "SDLPoP", "evmapy": set()}
    devs = {}
    try:
        B._procs = lambda: {100: ("batocera-launch", 1, 0), 200: (st["comm"], 100, 0), 300: ("evmapy", 1, 0)}
        B._launcher = lambda procs: 100
        B._stopping = lambda procs, launcher: False
        B._cmdline = lambda pid: argv
        B._descendants = lambda procs, pid: list(st["kids"]) if pid == 100 else []
        B._program = lambda procs, launcher: 200
        B._age = lambda start, up=None: st["age"]
        G._reading = lambda pids: set(st["reading"]) | (st["evmapy"] if 300 in pids else set())
        G._nodes = lambda path: {path}
        G._Controller = lambda n, path, inputs: real_controller(n, path, inputs,
                                                                device=devs.setdefault(path, encoder()))
        G._config = lambda name, guid: real_config(name, guid, paths=(cfg,))

        gi = G.GameInput()
        gi.settle()
        check("another emulator, 1 s old: not known yet", (gi.netpad, gi.settled), (True, False))
        st["age"], st["reading"] = 3.0, {"/dev/input/event6"}
        gi.settle()
        check("3 s old, the game reads player 1's controller only: player 1 taken, still looking",
              (gi.netpad, gi.takes(1), gi.takes(2), gi.settled), (False, True, False, False))
        st["age"] = G.READ_WAIT + 1
        gi.settle()
        check("player 2's controller never opened: left out, settled", (gi.takes(2), gi.settled), (False, True))
        gi.button(1, "start", True)
        devs["/dev/input/event6"].take()
        gi.close()
        check("close lets go of what player 1 held", devs["/dev/input/event6"].take(), [(1, 297, 0), SYN])

        devs.clear()
        st["age"], st["reading"], st["evmapy"] = 3.0, {"/dev/input/event6"}, {"/dev/input/event6", "/dev/input/event7"}
        gi = G.GameInput()
        gi.settle()
        check("player 2's controller read by evmapy only (pads turned into keys): taken too",
              (gi.takes(1), gi.takes(2), gi.settled), (True, True, True))
        gi.close()

        devs.clear()
        st["reading"], st["evmapy"] = {"/dev/input/event6", "/dev/input/event7"}, set()
        gi = G.GameInput()
        gi.settle()
        check("the game reads both controllers: both taken, settled at once",
              (gi.takes(1), gi.takes(2), gi.settled), (True, True, True))
        gi.close()

        devs.clear()
        gi = G.GameInput()
        gi.close()                                          # the game ended while settle() looked at it
        gi.settle()
        check("a controller opened after the game ended is closed again, not taken",
              (gi.takes(1), devs["/dev/input/event6"].closed), (False, True))

        st["kids"], st["comm"] = [200], "retroarch"
        gi = G.GameInput()
        gi.settle()
        check("RetroArch with two controllers: the extra player is player 3",
              (gi.netpad, gi.extra, gi.settled, gi.takes(1)), (True, 3, True, False))
    finally:
        for mod, n, v in saved:
            setattr(mod, n, v)


# ---------------------------------------------------------------------------------------------- control.py
def piece(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def load_routes(path):
    """control.py's RetroArch class, routing and probe answers, without the rest of the panel."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    ns = {"socket": socket, "struct": struct, "asyncio": asyncio, "os": os, "log": logging.getLogger("check"),
          "P": type("P", (), {"game_running": staticmethod(lambda: True)}), "ra_unread": lambda port: 0,
          "BUTTONS": ("a", "b", "x", "y", "l", "r", "l2", "r2", "l3", "r3", "start", "select"), "AXES": ("x", "y")}
    for code in (piece(src, "RETROPAD = {", "_udp_fd = None"), piece(src, "class RetroArch:", "ra = RetroArch()"),
                 piece(src, "# player: 1 or 2 = that player in games", "def same_origin(")):
        exec(code, ns)
    return ns


class Sock:
    def __init__(self, log):
        self.log = log

    def sendto(self, pkt, addr):
        self.log.append(("udp", addr[1], pkt))

    def setblocking(self, b):
        pass


class FakePad:
    """RetroPie's menu pad as control.py sees it (its own Pad): no takes_menus, no does()."""

    def __init__(self, log):
        self.log = log

    def button(self, n, d, *menus):
        self.log.append(("pad.button", n, d) + menus)   # (a menus passed on to it shows, and the comparison fails)

    def axis(self, n, v):
        self.log.append(("pad.axis", n, v))


class MenuPad(FakePad):
    """Batocera's menu pad as control.py sees it (es_pad.EsHttpPad): it takes each browser's menu buttons."""
    takes_menus, extra = True, False

    def does(self, n, menus):
        self.log.append(("pad.does", n, menus))
        return {"a": "choose", "b": "back"}.get(n)


def fresh(ns):
    log = []
    ra = ns["RetroArch"]()
    ra.sock = Sock(log)
    ns.update(ra=ra, pad=FakePad(log), game_in=None)
    return ra, log


def unpack(entry):
    return (entry[1],) + struct.unpack("<iiiiHxx", entry[2])


def check_routes(ns):
    ra, log = fresh(ns)
    ra.running, ra.extra = True, 3                          # a RetroArch game; ES gave controllers to players 1, 2
    ns["route_button"]("b", True, 0)
    check("extra player's B: RetroArch's network pad of player 3", unpack(log[-1]), (55402, 2, 1, 0, 0, 1))
    ns["route_button"]("b", False, 0)
    check("and let go there", unpack(log[-1]), (55402, 2, 1, 0, 0, 0))
    ns["route_axis"]("x", 1, 0)
    check("extra player's right", unpack(log[-1]), (55402, 2, 1, 0, 7, 1))
    r = ns["probe_reply"]({"b": "a", "dry": 1, "probe": 1}, "btn", 0)
    check("probe: extra player -> p3", (r["to"], r["known"]), ("p3", True))
    r = ns["probe_reply"]({"s": 0, "dry": 1, "probe": 2}, "stick", 0)
    check("probe: extra player's stick -> p3", r["to"], "p3")
    ns["route_button"]("a", True, 1)
    ns["route_button"]("y", True, 0)
    n = len(log)
    ra.release_all()
    check("release_all reaches players 1 and 3", sorted(unpack(e)[0] for e in log[n:] if e[0] == "udp")[:3],
          [55400, 55402, 55402])

    class GameIn:                                           # an emulator that is not RetroArch
        def __init__(self):
            self.calls = []

        def takes(self, p):
            return p == 1

        def knows(self, p, kind, what):
            return what != "l3"

        def button(self, p, name, down):
            self.calls.append(("btn", p, name, down))

        def axis(self, p, name, v):
            self.calls.append(("axis", p, name, v))

        def stick(self, p, s, x, y):
            self.calls.append(("stick", p, s, x, y))

    ra, log = fresh(ns)
    gi = ns["game_in"] = GameIn()
    ra.running, ra.netpad = True, False
    ns["route_button"]("start", True, 1)
    ns["route_button"]("start", False, 1)
    ns["route_axis"]("y", -1, 1)
    ns["route_stick"](0, 100, 0, 1)
    ns["route_button"]("start", True, 0)
    check("player 1 into its own controller", gi.calls,
          [("btn", 1, "start", True), ("btn", 1, "start", False), ("axis", 1, "y", -1), ("stick", 1, 0, 100, 0)])
    check("nothing on the network pads", [e for e in log if e[0] == "udp"], [])
    r = ns["probe_reply"]({"b": "l3", "dry": 1, "probe": 3}, "btn", 1)
    check("probe: player 1 -> own1, a button it lacks", (r["to"], r["known"]), ("own1", False))
    ns["pad"].extra = False                                 # Batocera's menu pad
    r = ns["probe_reply"]({"b": "a", "dry": 1, "probe": 4}, "btn", 0)
    check("probe: extra player -> none", r["to"], "none")


def check_menus(ns):
    """control.py with a menu pad that takes each browser's menu buttons (Batocera): a press's "menus" goes along with
    the press and nothing else, the probe says what A and B do in the menus and nowhere else; with RetroPie's pad the
    field changes nothing."""
    ra, log = fresh(ns)
    ns["pad"] = MenuPad(log)
    press = {"t": "btn", "b": "a", "d": 1, "menus": "batocera"}
    check("menus: a press's choice goes along", ns["press_menus"](press), ("batocera",))
    check("menus: also when it is junk (es_pad turns it into the default)", ns["press_menus"](dict(press, menus=[1])),
          ([1],))
    check("menus: none sent, none passed", ns["press_menus"]({"t": "btn", "b": "a", "d": 1}), ())
    ns["route_button"]("a", True, 0, *ns["press_menus"](press))
    ns["route_button"]("a", False, 0, *ns["press_menus"](dict(press, d=0)))
    ns["route_button"]("b", True, 1, *ns["press_menus"]({"t": "btn", "b": "b", "d": 1}))
    check("menus: the press carries the choice, its release and a press without one do not",
          [e for e in log if e[0] == "pad.button"],
          [("pad.button", "a", True, "batocera"), ("pad.button", "a", False), ("pad.button", "b", True)])
    r = ns["probe_reply"](dict(press, probe=1, dry=1), "btn", 0)
    check("menus probe: what A does, asked with that browser's choice", (r["to"], r["does"], log[-1]),
          ("menu", "choose", ("pad.does", "a", "batocera")))
    r = ns["probe_reply"]({"b": "b", "d": 1, "probe": 2, "dry": 1}, "btn", 0)
    check("menus probe without a choice: the pad is asked with none", (r["does"], log[-1]),
          ("back", ("pad.does", "b", None)))
    r = ns["probe_reply"]({"b": "x", "d": 1, "probe": 3, "dry": 1, "menus": "batocera"}, "btn", 0)
    check("menus probe of X: does is None", ("does" in r, r["does"]), (True, None))
    r = ns["probe_reply"]({"a": "x", "v": 1, "probe": 4, "dry": 1, "menus": "batocera"}, "axis", 0)
    check("menus probe of the D-pad: no does", "does" in r, False)
    ra.running = True
    n = len(log)
    ns["route_button"]("a", True, 1, *ns["press_menus"](press))
    check("a game: player 1's A goes to its network pad, nothing to the menu pad", [e[0] for e in log[n:]], ["udp"])
    r = ns["probe_reply"](dict(press, probe=5, dry=1), "btn", 1)
    check("a game: the probe has no does", (r["to"], "does" in r), ("p1", False))
    r = ns["probe_reply"](dict(press, probe=6, dry=1), "btn", 0)
    check("a game, the extra player with no pad there: no does", (r["to"], "does" in r), ("none", False))
    ra.running = False
    ns["pad"] = FakePad(log)                                # RetroPie's
    check("RetroPie: a press's menus is not passed on", ns["press_menus"](press), ())
    r = ns["probe_reply"](dict(press, probe=7, dry=1), "btn", 0)
    check("RetroPie: the probe in the menus has no does", (r["to"], "does" in r), ("menu", False))


def check_es_pad():
    """es_pad: which of the web pad's A and B chooses in ES's menus for each browser's choice (MENUS) and each state of
    Batocera's "Switch confirm & cancel buttons", what EsHttpPad sends ES for those presses, and its does()."""
    junk = (None, "", "RetroPie", "junk", 3, ["batocera"], True)
    for switched in (False, True):
        es = "a" if switched else "b"                       # ES's own button that chooses
        check("switch %s: by default A chooses" % ("on" if switched else "off"),
              [E.menu_ok_button(switched)] + [E.menu_ok_button(switched, m) for m in ("retropie",) + junk],
              ["a"] * (2 + len(junk)))
        check("switch %s: Batocera's own buttons choose with %s" % ("on" if switched else "off", es.upper()),
              E.menu_ok_button(switched, "batocera"), es)
        for menus in E.MENUS:
            ins = E.menu_inputs(switched, menus)
            ok = E.menu_ok_button(switched, menus)
            check("switch %s, %s: the web pad's %s sends ES's choose, the other its back, the rest as before"
                  % ("on" if switched else "off", menus, ok.upper()),
                  ins, dict(E.BUTTON_INPUTS, **{ok: es, E.OTHER[ok]: E.OTHER[es]}))
    saved = E.buttons_switched
    try:
        for switched in (False, True):
            E.buttons_switched = lambda: switched
            sent, done = [], threading.Event()

            def send(name):
                sent.append(name)
                if len(sent) == 5:
                    done.set()

            p = E.EsHttpPad(send=send)
            for name, menus in (("a", None), ("a", "retropie"), ("a", "batocera"), ("b", "batocera"), ("b", "junk")):
                p.button(name, True, menus)
                p.button(name, False)
            done.wait(3)
            es = "a" if switched else "b"
            # by default A goes to ES as its choose and B as its back; Batocera's own buttons go to ES as they are
            check("switch %s: A, A (RetroPie's), A, B (Batocera's), B (junk) reach ES" % ("on" if switched else "off"),
                  sent, [es, es, "a", "b", E.OTHER[es]])
            check("switch %s: does()" % ("on" if switched else "off"),
                  [p.does("a"), p.does("b", "retropie"), p.does("a", "batocera"), p.does("b", "batocera"),
                   p.does("x", "batocera"), p.does("up")],
                  ["choose", "back", "choose" if switched else "back", "back" if switched else "choose", None, None])
    finally:
        E.buttons_switched = saved


def ws_menus(ns, data):
    """A press message's extra arguments, as that control.py's WebSocket handler passes them to route_button (an
    older one passes none)."""
    return ns["press_menus"](data) if "press_menus" in ns else ()


def run_sequence(ns, seed, n=400):
    ra, log = fresh(ns)
    r = random.Random(seed)
    for i in range(n):
        if r.random() < 0.05:
            ra.running = not ra.running
            log.append(("running", ra.running))
            continue
        if r.random() < 0.03:
            ra.release_all()
            log.append(("release_all",))
            continue
        player, k = r.choice((0, 1, 2)), r.random()
        menus = r.choice((None, None, "batocera", "retropie", "junk", 3))   # a press's "menus" (None: not sent)
        if k < 0.45:
            data = {"t": "btn", "b": r.choice(ns["BUTTONS"] + ("up", "bogus")), "d": int(r.random() < 0.5)}
            if menus is not None:
                data["menus"] = menus
            ns["route_button"](data["b"], data["d"] == 1, player, *ws_menus(ns, data))
        elif k < 0.75:
            ns["route_axis"](r.choice(("x", "y", "z")), r.choice((-1, 0, 1)), player)
        elif k < 0.9:
            ns["route_stick"](r.choice((0, 1)), r.choice((0, 0, 100, -32767, 32767)), r.choice((0, 5000, -5000)),
                              player)
        else:
            kind = r.choice(("btn", "axis", "stick"))
            data = {"t": kind, "b": r.choice(ns["BUTTONS"]), "a": r.choice(("x", "y")), "v": r.choice((-1, 0, 1)),
                    "s": r.choice((0, 1, 2)), "probe": i, "dry": 1}
            if menus is not None:
                data["menus"] = menus
            log.append(("probe", json.dumps(ns["probe_reply"](data, kind, player), sort_keys=True)))
    log.append(("held", sorted((k, sorted(v)) for k, v in ra.held.items())))
    return log


def check_watch(path):
    """control.py's settle_game_input and its place in watch_game: what players 1 and 2 hold on the network pads
    stays held when only the extra player gets a pad, is let go when the game turns out to read none, and a settle()
    that raises does not end the watcher; the panel's stop closes the game's controllers."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    check("the panel's stop lets go of the game's controllers", "app.on_shutdown.append(stop_game_input)" in src, True)

    class Stop(Exception):
        pass

    sleeps = []

    async def sleep(t):
        sleeps.append(t)
        if len(sleeps) >= 3:
            raise Stop()

    async def run_blocking(fn, *args):
        return fn(*args)

    fake_asyncio = type("asyncio", (), {"sleep": staticmethod(sleep), "ensure_future": staticmethod(lambda c: c),
                                        "get_running_loop": staticmethod(asyncio.get_running_loop)})
    ns = {"socket": socket, "struct": struct, "asyncio": fake_asyncio, "os": os, "log": logging.getLogger("check"),
          "P": type("P", (), {"game_running": staticmethod(lambda: True)}), "ra_unread": lambda port: 0,
          "run_blocking": run_blocking}
    for code in (piece(src, "RETROPAD = {", "_udp_fd = None"), piece(src, "class RetroArch:", "ra = RetroArch()"),
                 piece(src, "async def watch_game(", "# MediaMTX tells browsers")):
        exec(code, ns)
    log = []
    ra = ns["ra"] = ns["RetroArch"]()
    ra.sock, ra.running = Sock(log), True

    class GameIn:
        def __init__(self, netpad, extra, fail=False):
            self.netpad, self.extra, self.settled, self.fail, self.calls, self.closed = True, None, False, fail, 0, 0
            self.want = (netpad, extra)

        def settle(self):
            self.calls += 1
            if self.fail:
                raise ValueError("a made-up bug")
            self.netpad, self.extra = self.want
            self.settled = True

        def close(self):
            self.closed += 1

    def run(coro):
        try:
            coro.send(None)
        except StopIteration:
            pass

    ra._send(1, 8, True)                                    # player 1 holds A on its network pad
    ns["game_in"] = GameIn(True, 3)
    n = len(log)
    run(ns["settle_game_input"]())
    check("the extra player gets player 3's pad: player 1's A stays held", (log[n:], ra.extra, sorted(ra.held[1])),
          ([], 3, [8]))
    ns["game_in"] = gi = GameIn(False, None)
    run(ns["settle_game_input"]())
    check("the game reads no network pad: player 1's A is let go", [unpack(e)[1:] for e in log[n:]],
          [(0, 1, 0, 8, 0)])
    check("and the network pads are off", (ra.netpad, ra.extra), (False, None))
    ns["end_game_input"]()
    check("the game ends: its controllers closed, network pads back", (gi.closed, ra.netpad, ns["game_in"]),
          (1, True, None))

    ns["game_in"] = gi = GameIn(True, 3, fail=True)
    async def recover():
        pass

    ns["takeover"] = type("T", (), {"recover": staticmethod(recover)})
    app = {}

    async def watch():
        await ns["watch_game"](app)
        try:
            await app["game_watch"]
        except Stop:
            pass

    logging.getLogger("check").disabled = True              # (the made-up bug's traceback)
    asyncio.run(watch())
    logging.getLogger("check").disabled = False
    check("a settle() that raises: asked once, marked settled, the watcher goes on",
          (gi.calls, gi.settled, len(sleeps)), (1, True, 3))
    ns["game_in"] = gi
    run(ns["stop_game_input"](None))
    check("the panel stops: the game's controllers are closed", (gi.closed, ns["game_in"]), (1, None))


def check_against(old_path, new):
    old = load_routes(old_path)
    differ = 0
    for seed in range(300):
        a, b = run_sequence(old, seed), run_sequence(new, seed)
        if a != b:
            differ += 1
            where = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            print("      seed %d differs at step %d: %r / %r" % (seed, where, a[where:where + 1], b[where:where + 1]))
    check("RetroPie (no game_input): 300 random message sequences as before", differ, 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--against", help="an older control.py to compare the RetroPie routing with")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, "es_input_players.cfg")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(ES_PLAYERS)
        check_game_pad(cfg)
    check_es_pad()
    new = load_routes(os.path.join(REPO, "pi", "opt", "arcade-panel", "control.py"))
    check_routes(new)
    check_menus(new)
    check_watch(os.path.join(REPO, "pi", "opt", "arcade-panel", "control.py"))
    if args.against:
        check_against(args.against, new)
    print("%d check(s) failed" % len(failures) if failures else "all good")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
