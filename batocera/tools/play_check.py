#!/usr/bin/env python3
"""Drive the panel as its pages do (HTTP API and WebSocket) on a Batocera test VM, for the "Playing" checks: the Games
page, the game menu, the speakers, the web pad in EmulationStation's menus and in games, the Controls page's probe and
the phone sign-in. Run it inside the VM, with the panel's environment (aiohttp and bcrypt):

    . /userdata/system/retropie-web/etc/env.sh; python3 play_check.py [--role admin|user] STEP...

Signing in: a temporary account (random name and password, made here) is appended to $ARCADE_LOGIN_FILE for the run
and removed again at the end, whatever happens; control.py reads the file again when it changes. Nothing else is
written outside OUT (/tmp/parity-play): screenshots (x11grab of :0) and the run's log. Never point this at a machine
someone plays on: it starts and quits games and presses buttons.

Steps (one per argument; ":" separates a step's words, so a step needs no quoting):
  library                    every system, its games and their box art, as the Games page reads them
  find:SYSTEM:TEXT           remember the first game of SYSTEM whose name contains TEXT (for launch)
  launch[:SYSTEM:TEXT]       POST /api/library/launch, and follow the busy texts until they end
  launch-nowait:SYSTEM:TEXT  the same without waiting (to try what is refused meanwhile)
  quit / quit-nowait         POST /api/library/quit (Back to menu), then follow the busy texts
  player:N                   the panel's player (0 extra, 1, 2), as the main page's player switch sends it
  p:N                        the player put in this run's messages from now on (as a phone or a browser pad)
  menus:retropie|batocera|none   the menu buttons put in this run's button messages from now on (the Controls page's
                             "Menu buttons": "menus" in each press; none sends no "menus", as a page set to the default)
  client:N                   send from browser N from now on: another WebSocket of this session, with its own player
                             and menu buttons (client 1 is the first; a new one starts with neither set)
  tap:BTN[:SECONDS]          press and let go (a b x y l r l2 r2 l3 r3 start select)
  hold:BTN:SECONDS           the same, held longer
  chord:A+B+C[:SECONDS]      buttons held together (chord:l+r+select is the DualShock's ANALOG button)
  dir:left|right|up|down:SECONDS   the D-pad (axis messages), held
  stick:S:X:Y:SECONDS        analog stick S (0 left, 1 right) at X, Y (-1..1), then back to the centre
  stickbg:S:X:Y:SECONDS      the same, while the next steps already run (a shot while the stick is held)
  cmd:NAME[:WAIT]            the game menu's command (QUIT, SAVE_STATE, ...), as {"t": "cmd"}
  probe:btn:NAME | probe:axis:x|y:V | probe:stick:S   the Controls page's dry probe: where it would go
  audio | volume:V | mute:0|1    GET /api/audio, POST {"volume"}, POST {"muted"}
  padcode                    the phone dialog: POST /api/pad-code, /api/pad-url, QR codes, then sign a "phone" in
                             with /auth/qr/CODE and check what it may do
  cookie                     this run's session cookie into OUT/cookie (to ask from the PC meanwhile)
  creds                      this run's account name and password into OUT/creds (for a browser meanwhile)
  shot:NAME                  screenshot OUT/NAME.png; prints how much it differs from the screenshot before
  wait:SECONDS               sleep
  waitgame:0|1[:SECONDS]     until /status says a game runs (1) or not (0)
  state                      the last state message, and /status
  es                         EmulationStation's running game (its API, read only)"""
import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request

import aiohttp
import bcrypt

URL = os.environ.get("PANEL_URL", "http://127.0.0.1")
LOGIN = os.environ.get("ARCADE_LOGIN_FILE", "/userdata/system/retropie-web/state/login")
OUT = os.environ.get("PLAY_OUT", "/tmp/parity-play")
ES = "http://127.0.0.1:1234"
STATUS = "http://127.0.0.1:8890/status"     # control.py's own /status (only on the machine itself)
FFMPEG = "/usr/bin/ffmpeg"
SIG_W, SIG_H = 64, 36                    # the screen's signature for "did it change": a tiny grey picture
T0 = time.monotonic()


def say(*parts, **data):
    line = "%7.2f %s" % (time.monotonic() - T0, " ".join(str(p) for p in parts))
    if data:
        line += " " + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    print(line, flush=True)
    with open(os.path.join(OUT, "log.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------------------------------------- the account
class TempAccount:
    """A throwaway account in the panel's login file for this run only."""

    def __init__(self, role):
        self.name = "pcheck" + secrets.token_hex(4)
        self.password = secrets.token_urlsafe(18)
        self.role = role

    def __enter__(self):
        h = bcrypt.hashpw(self.password.encode(), bcrypt.gensalt(10)).decode()
        with open(LOGIN, "a") as f:
            f.write("%s %s %s\n" % (self.name, h, self.role))
        return self

    def __exit__(self, *exc):
        with open(LOGIN) as f:
            lines = f.readlines()
        keep = [ln for ln in lines if not ln.startswith(self.name + " ")]
        tmp = LOGIN + ".pcheck"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.writelines(keep)
        os.replace(tmp, LOGIN)
        say("account", self.name, "removed", lines_before=len(lines), lines_after=len(keep))


# ---------------------------------------------------------------------------------------------- the screen
_last_sig = {"sig": None, "name": None}


def _signature(png):
    r = subprocess.run([FFMPEG, "-loglevel", "error", "-i", png, "-vf", "scale=%d:%d,format=gray" % (SIG_W, SIG_H),
                        "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=20)
    return r.stdout if len(r.stdout) == SIG_W * SIG_H else None


def diff(a, b):
    """Mean difference of two signatures, 0..255."""
    return round(sum(abs(x - y) for x, y in zip(a, b)) / len(a), 2) if a and b else None


def shot(name):
    png = os.path.join(OUT, name + ".png")
    env = dict(os.environ, DISPLAY=":0", XAUTHORITY="/var/lib/.Xauthority")
    subprocess.run([FFMPEG, "-loglevel", "error", "-f", "x11grab", "-i", ":0", "-frames:v", "1", "-y", png],
                   env=env, stdin=subprocess.DEVNULL, timeout=20)
    sig = _signature(png)
    d = diff(_last_sig["sig"], sig)
    say("shot", name, vs=_last_sig["name"], diff=d)
    _last_sig.update(sig=sig, name=name)
    return sig


def status():
    with urllib.request.urlopen(STATUS, timeout=3) as r:
        return json.loads(r.read().decode())


def es_get(path):
    try:
        with urllib.request.urlopen(ES + path, timeout=3) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:                      # 201 is no error for urllib; others are
        return None, str(e)


# ---------------------------------------------------------------------------------------------- the panel
class Panel:
    def __init__(self, role):
        self.role, self.session, self.ws, self.reader = role, None, None, None
        self.states, self.probes, self.player, self.game = [], {}, None, None
        self.probe_id = 0
        self.menus = None                       # "menus" in each press (None: none sent)
        self.current, self.clients = 1, {}      # the browser sending now, and the others: {n: their ws and settings}

    async def open(self, account):
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Origin": URL})
        st, d = await self.post("/auth/login", {"user": account.name, "password": account.password})
        say("login", account.name, status=st, role=d.get("role") if isinstance(d, dict) else d)
        if st != 200:
            raise SystemExit("could not sign in")
        self.ws = await self.session.ws_connect(URL + "/ws", headers={"Origin": URL})
        self.reader = asyncio.ensure_future(self._read(self.ws))

    async def use_client(self, n):
        """Send from browser n from now on (its own WebSocket, player and menu buttons; opened when new)."""
        self.clients[self.current] = {"ws": self.ws, "reader": self.reader, "player": self.player, "menus": self.menus}
        if n not in self.clients:
            ws = await self.session.ws_connect(URL + "/ws", headers={"Origin": URL})
            self.clients[n] = {"ws": ws, "reader": asyncio.ensure_future(self._read(ws)), "player": None, "menus": None}
            await asyncio.sleep(0.3)
        c = self.clients[n]
        self.ws, self.reader, self.player, self.menus, self.current = c["ws"], c["reader"], c["player"], c["menus"], n

    async def close(self):
        self.clients[self.current] = {"ws": self.ws, "reader": self.reader}
        for c in self.clients.values():
            if c["ws"] is not None:
                await c["ws"].close()
            if c["reader"] is not None:
                c["reader"].cancel()
        if self.session is not None:
            await self.session.close()

    async def _read(self, ws):
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            m = json.loads(msg.data)
            if m.get("t") == "state":
                prev = self.states[-1] if self.states else {}
                self.states.append(dict(m, at=time.monotonic()))
                keys = ("game", "busy", "player", "system", "emulator", "rom")
                if any(prev.get(k) != m.get(k) for k in keys):
                    say("state", **{k: m.get(k) for k in keys})
            elif m.get("t") == "probe":
                self.probes[m.get("id")] = dict(m, at=time.monotonic())

    async def _answer(self, r):
        text = await r.text()
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, text[:300]

    async def get(self, path, raw=False):
        async with self.session.get(URL + path, allow_redirects=False) as r:
            if raw:
                return r.status, r.headers.get("Content-Type"), await r.read()
            return await self._answer(r)

    async def post(self, path, body=None):
        async with self.session.post(URL + path, json=body) as r:
            return await self._answer(r)

    def send(self, **m):
        if self.player is not None and m.get("t") in ("btn", "axis", "stick") and "p" not in m:
            m["p"] = self.player
        if self.menus is not None and m.get("t") == "btn" and "menus" not in m:
            m["menus"] = self.menus
        return self.ws.send_str(json.dumps(m))

    async def busy_until_clear(self, timeout=90):
        """Follow the busy texts (the pages' overlays) until none shows; [(text, seconds it showed)]."""
        start, seen, last = time.monotonic(), [], None
        await asyncio.sleep(0.3)
        while time.monotonic() - start < timeout:
            now = self.states[-1]["busy"] if self.states else None
            if now != last:
                seen.append([now, round(time.monotonic() - start, 2)])
                last = now
            if now is None and time.monotonic() - start > 1.0:
                break
            await asyncio.sleep(0.1)
        return seen


# ---------------------------------------------------------------------------------------------- the steps
async def step_library(pn, args):
    st, d = await pn.get("/api/library")
    say("GET /api/library", status=st, game=d.get("game"), rom=d.get("rom"), note=d.get("launchNote"))
    for s in d.get("systems", []):
        st2, g = await pn.get("/api/library/%s?offset=0&limit=120" % s["id"])
        games = g.get("games", []) if isinstance(g, dict) else []
        say("system", s["id"], name=s["name"], count=s["count"], art=s.get("art"), status=st2, total=g.get("total"),
            games=[(x["name"], x["image"], x["year"], x["genre"], x["players"]) for x in games])
        for x in games:
            st3, ctype, body = await pn.get("/api/library/%s/image?id=%s" % (s["id"], x["id"]), raw=True)
            say("  image", x["name"], has_art=x["image"], status=st3, type=ctype, bytes=len(body),
                jpeg=body[:3] == b"\xff\xd8\xff")


async def _find(pn, system, text):
    st, d = await pn.get("/api/library/%s?offset=0&limit=120&q=%s" % (system, urllib.request.quote(text)))
    games = d.get("games", []) if isinstance(d, dict) else []
    say("search", system, repr(text), status=st, total=d.get("total") if isinstance(d, dict) else d,
        found=[g["name"] for g in games])
    if not games:
        raise SystemExit("no game %r in %s" % (text, system))
    pn.game = (system, games[0])
    return pn.game


async def step_find(pn, args):
    await _find(pn, args[0], ":".join(args[1:]))


async def step_launch(pn, args, wait=True):
    if args:
        await _find(pn, args[0], ":".join(args[1:]))
    system, g = pn.game
    t = time.monotonic()
    if not wait:
        pn.pending = asyncio.ensure_future(pn.post("/api/library/launch", {"system": system, "id": g["id"]}))
        say("launch sent", system, g["name"])
        return
    st, d = await pn.post("/api/library/launch", {"system": system, "id": g["id"]})
    say("POST /api/library/launch", system, g["name"], status=st, answer=d, seconds=round(time.monotonic() - t, 2))
    say("busy", steps=await pn.busy_until_clear())
    say("status", **status())


async def step_launch_nowait(pn, args):
    await step_launch(pn, args, wait=False)


async def step_answer(pn, args):
    """The answer of the launch-nowait in flight."""
    st, d = await pn.pending
    say("launch answer", status=st, answer=d)


async def step_quit(pn, args, wait=True):
    t = time.monotonic()
    st, d = await pn.post("/api/library/quit")
    say("POST /api/library/quit", status=st, answer=d, seconds=round(time.monotonic() - t, 2))
    if wait and st == 200:
        say("busy", steps=await pn.busy_until_clear())


async def step_quit_nowait(pn, args):
    await step_quit(pn, args, wait=False)


async def step_player(pn, args):
    await pn.ws.send_str(json.dumps({"t": "player", "p": int(args[0])}))
    await asyncio.sleep(0.3)


async def step_p(pn, args):
    pn.player = int(args[0])
    say("messages carry player", pn.player)


async def step_menus(pn, args):
    pn.menus = None if args[0] == "none" else args[0]
    say("presses carry menus", pn.menus, client=pn.current)


async def step_client(pn, args):
    await pn.use_client(int(args[0]))
    say("sending from client", pn.current, player=pn.player, menus=pn.menus, clients=status().get("clients"))


async def step_tap(pn, args):
    b, secs = args[0], float(args[1]) if len(args) > 1 else 0.1
    await pn.send(t="btn", b=b, d=1)
    await asyncio.sleep(secs)
    await pn.send(t="btn", b=b, d=0)
    await asyncio.sleep(0.05)


step_hold = step_tap


async def step_chord(pn, args):
    """chord:l+r+select[:SECONDS]: buttons held together, as the DualShock's ANALOG button sends them."""
    names, secs = args[0].split("+"), float(args[1]) if len(args) > 1 else 0.3
    for b in names:
        await pn.send(t="btn", b=b, d=1)
    await asyncio.sleep(secs)
    for b in reversed(names):
        await pn.send(t="btn", b=b, d=0)
    await asyncio.sleep(0.05)


DIRS = {"left": ("x", -1), "right": ("x", 1), "up": ("y", -1), "down": ("y", 1)}


async def step_dir(pn, args):
    axis, v = DIRS[args[0]]
    secs = float(args[1]) if len(args) > 1 else 0.1
    await pn.send(t="axis", a=axis, v=v)
    await asyncio.sleep(secs)
    await pn.send(t="axis", a=axis, v=0)
    await asyncio.sleep(0.05)


async def step_stick(pn, args):
    s, x, y = int(args[0]), float(args[1]), float(args[2])
    secs = float(args[3]) if len(args) > 3 else 0.5
    # as the pages send a held stick: the value again now and then (here every 50 ms), then the centre
    end = time.monotonic() + secs
    while time.monotonic() < end:
        await pn.send(t="stick", s=s, x=int(x * 32767), y=int(y * 32767))
        await asyncio.sleep(0.05)
    await pn.send(t="stick", s=s, x=0, y=0)
    await asyncio.sleep(0.05)


async def step_stickbg(pn, args):
    """stickbg:S:X:Y:SECONDS: the same as stick, while the next steps go on (a screenshot while it is held)."""
    asyncio.ensure_future(step_stick(pn, args))
    await asyncio.sleep(0.15)


async def step_cmd(pn, args):
    await pn.send(t="cmd", c=args[0])
    say("cmd", args[0])
    await asyncio.sleep(float(args[1]) if len(args) > 1 else 0.5)


async def step_probe(pn, args):
    pn.probe_id += 1
    pid, kind = pn.probe_id, args[0]
    m = {"t": kind, "probe": pid, "dry": 1}
    if pn.player is not None:
        m["p"] = pn.player
    if kind == "btn":
        m.update(b=args[1], d=1)
        if pn.menus is not None:
            m["menus"] = pn.menus
    elif kind == "axis":
        m.update(a=args[1], v=int(args[2]))
    else:
        m.update(s=int(args[1]), x=20000, y=0)
    t = time.monotonic()
    await pn.send(**m)
    while pid not in pn.probes and time.monotonic() - t < 3:
        await asyncio.sleep(0.002)
    r = pn.probes.get(pid)
    say("probe", kind, *args[1:], p=m.get("p"), menus=m.get("menus"), to=r and r["to"], known=r and r["known"],
        does=r and r.get("does", "(no does)"), sent=r and r["sent"], game=r and r["game"],
        ms=r and round((r["at"] - t) * 1000, 1))


async def step_audio(pn, args):
    st, d = await pn.get("/api/audio")
    say("GET /api/audio", status=st, answer=d)


async def step_volume(pn, args):
    st, d = await pn.post("/api/audio", {"volume": float(args[0])})
    say("POST /api/audio volume", args[0], status=st, answer=d)


async def step_mute(pn, args):
    st, d = await pn.post("/api/audio", {"muted": args[0] == "1"})
    say("POST /api/audio muted", args[0], status=st, answer=d)


async def step_padcode(pn, args):
    st, d = await pn.post("/api/pad-code")
    say("POST /api/pad-code", status=st, answer={k: (v[:6] + "..." if k == "code" else v) for k, v in d.items()})
    code = d["code"]
    st, urls = await pn.get("/api/pad-url")
    say("GET /api/pad-url", status=st, answer=urls)
    for kind in ("name", "ip"):
        st, ctype, body = await pn.get("/api/qr/pad?kind=%s&code=%s" % (kind, code), raw=True)
        with open(os.path.join(OUT, "qr-%s.svg" % kind), "wb") as f:
            f.write(body)
        say("GET /api/qr/pad", kind=kind, status=st, type=ctype, bytes=len(body), svg=body.lstrip()[:5] == b"<?xml"
            or b"<svg" in body[:200])
    st, d = await pn.get("/api/pad-code?code=" + code)
    say("GET /api/pad-code (before the phone)", status=st, answer=d)
    # the phone: a browser of its own, no password
    phone = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"Origin": URL})
    try:
        async with phone.get(URL + "/auth/qr/" + code, allow_redirects=False) as r:
            say("phone GET /auth/qr/CODE", status=r.status, location=r.headers.get("Location"),
                cookie=bool(r.cookies.get("arcade_session")))
        async with phone.get(URL + "/auth/status") as r:
            say("phone /auth/status", status=r.status, answer=await r.json())
        for path in ("/pad.html", "/games.html", "/api/library", "/setup.html", "/api/system", "/api/users"):
            async with phone.get(URL + path, allow_redirects=False) as r:
                say("phone GET", path, status=r.status)
        async with phone.post(URL + "/api/pad-code") as r:
            say("phone POST /api/pad-code (may not hand out codes)", status=r.status, answer=await r.text())
        ws = await phone.ws_connect(URL + "/ws", headers={"Origin": URL})
        first = await ws.receive(timeout=3)
        say("phone ws", first=json.loads(first.data).get("t"))
        for p in (1, 2, 0):
            await ws.send_str(json.dumps({"t": "btn", "b": "a", "d": 1, "p": p, "probe": 100 + p, "dry": 1}))
            while True:
                m = json.loads((await ws.receive(timeout=3)).data)
                if m.get("t") == "probe":
                    break
            say("phone probe", p=p, to=m["to"], known=m["known"], sent=m["sent"])
        await ws.close()
        # a code nobody made: refused (and counted like a wrong password)
        async with phone.get(URL + "/auth/qr/" + "x" * 24, allow_redirects=False) as r:
            say("phone GET /auth/qr/<unknown>", status=r.status, location=r.headers.get("Location"))
    finally:
        await phone.close()
    st, d = await pn.get("/api/pad-code?code=" + code)
    say("GET /api/pad-code (after the phone)", status=st, answer=d)
    async with pn.session.delete(URL + "/api/pad-code?code=" + code) as r:
        say("DELETE /api/pad-code", status=r.status)
    st, d = await pn.get("/api/pad-code?code=" + code)
    say("GET /api/pad-code (after closing)", status=st, answer=d)


async def step_cookie(pn, args):
    """This run's session cookie into OUT/cookie (root only), for a check from another machine while it runs."""
    c = next((m.value for m in pn.session.cookie_jar if m.key == "arcade_session"), "")
    fd = os.open(os.path.join(OUT, "cookie"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, c.encode())
    os.close(fd)
    say("cookie written", bool(c))


async def step_creds(pn, args):
    """This run's account name and password into OUT/creds (root only), to sign a real browser in while it runs."""
    fd = os.open(os.path.join(OUT, "creds"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, ("%s\n%s\n" % (pn.account.name, pn.account.password)).encode())
    os.close(fd)
    say("creds written")


async def step_shot(pn, args):
    await asyncio.get_running_loop().run_in_executor(None, shot, args[0])


async def step_wait(pn, args):
    await asyncio.sleep(float(args[0]))


async def step_waitgame(pn, args):
    want, end = args[0] == "1", time.monotonic() + (float(args[1]) if len(args) > 1 else 30)
    while time.monotonic() < end:
        if status().get("game") == want:
            say("waitgame", want, "reached")
            return
        await asyncio.sleep(0.25)
    say("waitgame", want, "NOT reached")


async def step_state(pn, args):
    say("last state", **(pn.states[-1] if pn.states else {}))
    say("status", **status())


async def step_es(pn, args):
    st, d = es_get("/runningGame")
    say("ES /runningGame", status=st, game=d.get("name") if isinstance(d, dict) else d)


STEPS = {name[5:].replace("_", "-"): fn for name, fn in globals().items() if name.startswith("step_")}


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--role", default="admin", choices=("admin", "user"))
    ap.add_argument("steps", nargs="+")
    a = ap.parse_args()
    for s in a.steps:
        if s.split(":")[0] not in STEPS:
            raise SystemExit("unknown step %r (%s)" % (s, ", ".join(sorted(STEPS))))
    os.makedirs(OUT, exist_ok=True)
    with TempAccount(a.role) as acct:
        await asyncio.sleep(0.2)
        pn = Panel(a.role)
        try:
            pn.account = acct
            await pn.open(acct)
            await asyncio.sleep(0.5)
            for s in a.steps:
                name, *args = s.split(":")
                await STEPS[name](pn, args)
        finally:
            await pn.close()


if __name__ == "__main__":
    asyncio.run(main())
