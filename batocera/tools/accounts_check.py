#!/usr/bin/env python3
"""Accounts, devices, appearance and the System page of the installed panel, checked through its own address on a
Batocera test machine (the PC or Pi 3 VM). Runs on the machine, as root, with the panel's environment:

  . /userdata/system/retropie-web/etc/env.sh; python3 accounts_check.py [PART ...]
      PART: users lockout remember devices cli firstadmin appearance about system   (default: all of these)
            restart-es    restart EmulationStation through the System page's API and wait until it is back
  ... python3 accounts_check.py power reboot|poweroff     ask the panel to restart or shut down the machine
  ... python3 accounts_check.py pair PIN [--admin]          enter an app's 4-digit code on the Devices page
  ... python3 accounts_check.py devices                     list the paired and waiting devices
  ... python3 accounts_check.py unpair ID [--drop-empty]    unpair a device (and remove an empty devices file)

It signs in with a temporary administrator of its own (a line added to the login file, random password) and puts
back everything it changes, also when it is stopped: the login file byte for byte (the first-admin part changes
the admin/admin line, as a first sign-in does), the devices file, the appearance folder and the VERSION file.
Every request goes through Caddy on port 80, as a browser's does. Each part signs in from an address of its own
(127.0.0.11 and up), so the wrong passwords it sends never block 127.0.0.1, where other tools sign in.
Needs aiohttp and bcrypt (Batocera ships aiohttp; env.sh puts the panel's bcrypt on PYTHONPATH)."""
import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import time
import zlib

import aiohttp
import bcrypt

BASE_URL = "http://127.0.0.1"
ORIGIN = {"Origin": BASE_URL}
PANEL = os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web")
STATE = os.environ.get("STATE_DIRECTORY", os.path.join(PANEL, "state"))
LOGIN = os.environ.get("ARCADE_LOGIN_FILE", os.path.join(STATE, "login"))
DEVICES = os.environ.get("ARCADE_DEVICES_FILE", os.path.join(STATE, "devices"))
APPEARANCE = os.path.join(STATE, "appearance")
VERSION = os.path.join(PANEL, "app", "VERSION")
PASSWD = "arcade-panel-passwd"
ES_EXE = "/usr/bin/emulationstation"
PART_ADDR = {"users": 11, "lockout": 12, "remember": 13, "devices": 14, "cli": 15, "firstadmin": 16,
             "appearance": 17, "about": 18, "system": 19, "restart-es": 20, "power": 21, "pair": 22, "unpair": 22,
             "devices-list": 22}
DEFAULT_PARTS = ["users", "lockout", "remember", "devices", "cli", "firstadmin", "appearance", "about", "system"]
fails = 0


def check(what, ok, detail=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + what + (f"  ({detail})" if detail != "" and not ok else ""), flush=True)


def note(text):
    print("     " + text, flush=True)


# ------------------------------------------------------------------------------------------- putting things back
class Saved:
    """The files this tool may change, as they were, and how to put them back."""

    def __init__(self):
        self.login = self._read(LOGIN)
        self.devices = self._read(DEVICES)
        self.version = self._read(VERSION)
        self.appearance = None
        if os.path.isdir(APPEARANCE):
            self.appearance = {n: self._read(os.path.join(APPEARANCE, n)) for n in os.listdir(APPEARANCE)
                               if os.path.isfile(os.path.join(APPEARANCE, n))}
        self.done = False

    @staticmethod
    def _read(path):
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def restore(self, keep_devices=False):
        if self.done:
            return
        self.done = True
        put(LOGIN, self.login)
        if not keep_devices:
            put(DEVICES, self.devices)
        put(VERSION, self.version, mode=0o644)
        if self.appearance is None:
            shutil.rmtree(APPEARANCE, ignore_errors=True)
        else:
            os.makedirs(APPEARANCE, mode=0o755, exist_ok=True)
            for n in os.listdir(APPEARANCE):
                if n not in self.appearance:
                    os.remove(os.path.join(APPEARANCE, n))
            for n, data in self.appearance.items():
                put(os.path.join(APPEARANCE, n), data, mode=0o644)
        note("put back: the login file, " + ("" if keep_devices else "the devices file, ") +
             "the appearance and the VERSION file")


def put(path, data, mode=0o600):
    """Write a file back as it was (None: it did not exist). control.py re-reads the login and devices files when
    their mtime changes, so the new mtime always differs from the one before, even within one clock tick."""
    try:
        before = os.stat(path).st_mtime_ns
    except FileNotFoundError:
        before = None
    if data is None:
        if before is not None:
            os.remove(path)
        return
    tmp = path + ".parity-restore"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    t = time.time_ns()
    if before is not None and t <= before + 1_000_000:
        t = before + 1_000_000
    os.utime(path, ns=(t, t))


def append_login(line):
    with open(LOGIN, "rb") as f:
        data = f.read()
    put(LOGIN, data + (b"" if not data or data.endswith(b"\n") else b"\n") + line.encode() + b"\n")


def login_lines():
    with open(LOGIN) as f:
        return [ln.split() for ln in f if ln.strip()]


# ------------------------------------------------------------------------------------------- HTTP
def session(addr):
    """A browser of its own, connecting from 127.0.0.<addr> (an address of its own for the lockout)."""
    conn = aiohttp.TCPConnector(local_addr=(f"127.0.0.{addr}", 0), force_close=True)
    return aiohttp.ClientSession(connector=conn, cookie_jar=aiohttp.CookieJar(unsafe=True))


async def call(s, method, path, body=None, origin=True, headers=None, data=None, redirects=False):
    h = dict(ORIGIN if origin else {}, **(headers or {}))
    kw = {"json": body} if body is not None else {}
    if data is not None:
        kw = {"data": data}
    async with s.request(method, BASE_URL + path, headers=h, allow_redirects=redirects, **kw) as r:
        raw = await r.read()
        try:
            out = json.loads(raw)
        except ValueError:
            out = raw
        return r.status, out, r.headers


async def sign_in(s, user, password, remember=False):
    return await call(s, "POST", "/auth/login", {"user": user, "password": password, "remember": remember})


def new_name(prefix):
    return f"{prefix}-{secrets.token_hex(3)}"


def new_password():
    return secrets.token_urlsafe(15)


class Admin:
    """The temporary administrator: a line in the login file, removed by Saved.restore()."""

    def __init__(self):
        self.name, self.password = new_name("parity-adm"), new_password()
        hashed = bcrypt.hashpw(self.password.encode(), bcrypt.gensalt(12)).decode()
        append_login(f"{self.name} {hashed} admin")

    async def session(self, addr):
        s = session(addr)
        st, out, _ = await sign_in(s, self.name, self.password)
        if st != 200:
            await s.close()
            raise SystemExit(f"the temporary administrator could not sign in ({st} {out})")
        return s


def cookie_value(headers):
    m = re.search(r"arcade_session=([^;]+)", " ".join(headers.getall("Set-Cookie", [])))
    return m.group(1) if m else None


# ------------------------------------------------------------------------------------------- the parts
async def part_users(admin, addr):
    a = await admin.session(addr)
    u1, u1b, u2, u2b, stranger = (session(addr) for _ in range(5))
    try:
        st, out, _ = await call(a, "GET", "/api/users")
        check("the Users list answers an administrator", st == 200 and admin.name in [u["name"] for u in out["users"]]
              and out["you"] == admin.name, (st, out))
        n1, p1 = new_name("parity-u"), new_password()
        st, out, _ = await call(a, "POST", "/api/users", {"name": n1, "role": "user", "password": p1})
        check("add a regular user with a password", st == 200 and out["oneTimePassword"] is None and
              any(u["name"] == n1 and u["role"] == "user" and not u["mustChange"] for u in out["users"]), (st, out))
        st, out, _ = await call(a, "POST", "/api/users", {"name": n1, "role": "user", "password": p1})
        check("a second user of that name is refused", st == 409, (st, out))
        st, out, _ = await call(a, "POST", "/api/users", {"name": "bad name!", "role": "user", "password": p1})
        check("a name with a space or ! is refused", st == 400, (st, out))
        st, out, _ = await call(a, "POST", "/api/users", {"name": new_name("parity-x"), "role": "user", "password": "short"})
        check("a password under 8 characters is refused", st == 400 and "8" in out.get("error", ""), (st, out))
        st, out, _ = await call(a, "POST", "/api/users", {"name": new_name("parity-x"), "role": "boss", "password": p1})
        check("an unknown role is refused", st == 400, (st, out))
        st, out, _ = await call(a, "POST", "/api/users", {"name": new_name("parity-x"), "role": "user", "password": p1},
                                origin=False)
        check("adding needs the page's own origin (no cross-site posts)", st == 403, st)

        st, out, _ = await sign_in(u1, n1, p1)
        check("the new user signs in as a regular user", st == 200 and out["role"] == "user" and not out["mustChange"], (st, out))
        st, _, _ = await call(u1, "GET", "/")
        check("... and gets the panel", st == 200, st)
        st, _, _ = await call(u1, "GET", "/api/users")
        check("... but not the admin API", st == 403, st)
        st, out, _ = await call(u1, "GET", "/users.html")
        check("... nor the admin pages (Caddy asks the panel)", st == 403 and b"administrators" in out, st)

        n2 = new_name("parity-otp")
        st, out, _ = await call(a, "POST", "/api/users", {"name": n2, "role": "user"})
        otp = out.get("oneTimePassword") if isinstance(out, dict) else None
        check("add a user without a password: a one-time password, shown once",
              st == 200 and otp and re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", otp) and
              any(u["name"] == n2 and u["mustChange"] for u in out["users"]), (st, out))
        st, out, _ = await sign_in(u2, n2, otp)
        check("signing in with it says a new password is needed", st == 200 and out["mustChange"] is True, (st, out))
        st, _, h = await call(u2, "GET", "/")
        check("until then pages go to the change form", st == 302 and h.get("Location") == "/login?change=1",
              (st, h.get("Location")))
        st, _, _ = await call(u2, "GET", "/api/audio")
        check("... and the API answers 401", st == 401, st)
        p2 = new_password()
        st, out, _ = await call(u2, "POST", "/auth/password", {"current": otp, "password": p2})
        check("the one-time password is replaced", st == 200 and out["mustChange"] is False, (st, out))
        st, _, _ = await call(u2, "GET", "/")
        check("... and the panel opens", st == 200, st)

        st, out, _ = await call(a, "PUT", f"/api/users/{n1}", {"role": "admin"})
        check("make the user an administrator", st == 200 and any(u["name"] == n1 and u["role"] == "admin"
                                                                  for u in out["users"]), (st, out))
        st, _, _ = await call(u1, "GET", "/api/users")
        check("... the admin API opens for their session at once", st == 200, st)
        st, out, _ = await call(a, "PUT", f"/api/users/{n1}", {"role": "user"})
        st2, _, _ = await call(u1, "GET", "/api/users")
        check("make them a regular user again: closed at once", st == 200 and st2 == 403, (st, st2))

        st, out, _ = await sign_in(u1b, n1, p1)
        p1new = new_password()
        st, out, _ = await call(a, "PUT", f"/api/users/{n1}", {"password": p1new})
        check("reset a user's password", st == 200 and out["oneTimePassword"] is None, (st, out))
        sa, _, _ = await call(u1, "GET", "/auth/status")
        sb, _, _ = await call(u1b, "GET", "/auth/status")
        check("... signs that user out on every device", sa == 401 and sb == 401, (sa, sb))
        st, _, _ = await sign_in(stranger, n1, p1)
        st2, _, _ = await sign_in(u1, n1, p1new)
        check("... the old password no longer works, the new one does", st == 401 and st2 == 200, (st, st2))
        st, out, _ = await call(a, "PUT", f"/api/users/{n1}", {"oneTime": True})
        otp1 = out.get("oneTimePassword") if isinstance(out, dict) else None
        sa, _, _ = await call(u1, "GET", "/auth/status")
        check("reset to a one-time password: shown once, signs the user out", st == 200 and otp1 and sa == 401, (st, out, sa))
        st, out, _ = await sign_in(u1, n1, otp1)
        check("... signing in with it asks for a new password", st == 200 and out["mustChange"] is True, (st, out))

        await sign_in(u2b, n2, p2)
        p2new = new_password()
        st, out, _ = await call(u2, "POST", "/auth/password", {"current": p2, "password": p2new})
        sa, _, _ = await call(u2, "GET", "/auth/status")
        sb, _, _ = await call(u2b, "GET", "/auth/status")
        check("changing your own password: this browser stays signed in, the others are signed out",
              st == 200 and sa == 200 and sb == 401, (st, sa, sb))
        st, out, _ = await call(u2, "POST", "/auth/password", {"current": p2new, "password": p2new})
        check("... a new password must differ from the current one", st == 400, (st, out))

        st, out, _ = await call(a, "PUT", f"/api/users/{admin.name}", {"role": "user"})
        check("an administrator can't change their own account on the Users page", st == 400, (st, out))
        st, out, _ = await call(a, "DELETE", f"/api/users/{admin.name}")
        check("... nor remove it", st == 400, (st, out))
        st, out, _ = await call(a, "DELETE", f"/api/users/{n1}")
        check("remove a user", st == 200 and n1 not in [u["name"] for u in out["users"]], (st, out))
        sa, _, _ = await call(u1, "GET", "/auth/status")
        check("... their session ends at once", sa == 401, sa)
        st, out, _ = await call(a, "DELETE", f"/api/users/{n2}")
        check("remove the other one", st == 200, (st, out))
        names = [ln[0] for ln in login_lines()]
        check("the login file no longer has them", n1 not in names and n2 not in names, names)
    finally:
        for s in (a, u1, u1b, u2, u2b, stranger):
            await s.close()


async def part_lockout(admin, addr):
    s, other = session(addr), session(addr + 100)
    try:
        t0 = time.monotonic()
        codes = []
        for _ in range(5):
            st, _, _ = await sign_in(s, admin.name, "wrong-" + new_password())
            codes.append(st)
        check("five wrong passwords: refused one by one", codes == [401] * 5, codes)
        st, out, _ = await sign_in(s, admin.name, admin.password)
        m = re.search(r"Try again in (\d+) s", out.get("error", "") if isinstance(out, dict) else "")
        wait = int(m.group(1)) if m else 0
        check("the sixth try, even with the right password: blocked for about a minute",
              st == 429 and 50 <= wait <= 61, (st, out))
        st, out, _ = await call(s, "POST", "/auth/pair", {"name": "parity-blocked"})
        check("... pairing requests from that address too", st == 429, (st, out))
        st, _, _ = await sign_in(other, admin.name, admin.password)
        check("another address can still sign in", st == 200, st)
        note(f"waiting {wait + 1} s for the block to end ({time.monotonic() - t0:.0f} s since the first wrong password)")
        await asyncio.sleep(wait + 1)
        st, out, _ = await sign_in(s, admin.name, admin.password)
        check("after the wait the right password works again", st == 200, (st, out))
        codes = []
        for _ in range(4):
            st, _, _ = await sign_in(s, admin.name, "wrong-" + new_password())
            codes.append(st)
        st, out, _ = await sign_in(s, admin.name, admin.password)
        check("a successful sign-in starts the count anew (4 wrong, then right: in)", codes == [401] * 4 and st == 200,
              (codes, st, out))
    finally:
        await s.close()
        await other.close()


async def part_remember(admin, addr):
    s1, s2 = session(addr), session(addr)
    try:
        st, out, h = await sign_in(s1, admin.name, admin.password, remember=False)
        cookies = " ".join(h.getall("Set-Cookie", []))
        v = cookie_value(h)
        left = int(v.split(":")[1]) - time.time() if v else 0
        check("without Keep me signed in: a browser-session cookie (no Max-Age), valid 12 hours at most",
              st == 200 and "Max-Age" not in cookies and 43100 < left <= 43200, (st, cookies, left))
        check("... HttpOnly and SameSite=Lax", "HttpOnly" in cookies and "SameSite=Lax" in cookies, cookies)
        st, out, h = await sign_in(s2, admin.name, admin.password, remember=True)
        cookies = " ".join(h.getall("Set-Cookie", []))
        v = cookie_value(h)
        left = int(v.split(":")[1]) - time.time() if v else 0
        check("with Keep me signed in: kept 30 days (Max-Age=2592000)",
              st == 200 and "Max-Age=2592000" in cookies and 2591900 < left <= 2592000, (st, cookies, left))
        st, out, _ = await call(s2, "GET", "/login")
        check("the sign-in page has the Keep me signed in box (ticked)",
              st == 200 and b'id="remember" checked' in out, st)
        st, _, _ = await call(s2, "POST", "/auth/logout", {})
        st2, _, _ = await call(s2, "GET", "/auth/status")
        check("signing out ends the session in that browser", st == 200 and st2 == 401, (st, st2))
    finally:
        await s1.close()
        await s2.close()


async def part_devices(admin, addr):
    a = await admin.session(addr)
    app, tv, phone, stranger = (session(addr) for _ in range(4))
    try:
        st, out, _ = await call(app, "POST", "/auth/pair", origin=False, data="name=x",
                                headers={"Content-Type": "text/plain"})
        check("pairing needs JSON (no cross-site form posts)", st == 415, st)
        st, p, _ = await call(app, "POST", "/auth/pair", {"name": "Parity TV", "model": "Test ATV"}, origin=False)
        check("a pairing request gets a 4-digit code for 5 minutes",
              st == 200 and re.fullmatch(r"\d{4}", p.get("pin", "")) and p.get("seconds") == 300, (st, p))
        req = p["request"]
        st, out, _ = await call(app, "GET", f"/auth/pair/{req}", origin=False)
        check("... the app waits", out.get("status") == "waiting", out)
        st, h, _ = await call(app, "GET", "/auth/hello", origin=False)
        check("hello: this is a panel that can pair", h.get("app") == "retropie-web" and h.get("pairing") is True, h)
        st, d, _ = await call(a, "GET", "/api/devices")
        mine = [w for w in d["waiting"] if w["name"] == "Parity TV"]
        check("the Devices page lists it as waiting, without its code", len(mine) == 1 and "pin" not in json.dumps(mine), d)
        wrong = "0000" if p["pin"] != "0000" else "1111"
        st, out, _ = await call(a, "POST", "/api/devices/pair", {"pin": wrong})
        check("a wrong code pairs nothing", st == 404, (st, out))
        st, out, _ = await call(a, "POST", "/api/devices/pair", {"pin": p["pin"]}, origin=False)
        check("pairing needs the page's own origin", st == 403, st)
        st, d, _ = await call(a, "POST", "/api/devices/pair", {"pin": p["pin"]})
        dev = next((x for x in d.get("devices", []) if x["id"] == d.get("paired", {}).get("id")), None)
        check("the right code pairs it, as a regular user", st == 200 and dev and dev["role"] == "user", (st, d))
        dev_id = dev["id"]
        st, out, _ = await call(app, "GET", f"/auth/pair/{req}", origin=False)
        key = out.get("key")
        check("the app gets its key", out.get("status") == "paired" and key and out.get("id") == dev_id, out)
        st, out, _ = await call(app, "GET", f"/auth/pair/{req}", origin=False)
        check("... only once", out.get("status") == "expired" and "key" not in out, out)
        with open(DEVICES) as f:
            stored = f.read()
        check("the arcade keeps only the key's hash, readable by root only",
              key not in stored and dev_id in stored and (os.stat(DEVICES).st_mode & 0o077) == 0)
        auth = {"Authorization": "Bearer " + key}
        st, h, _ = await call(app, "GET", "/auth/hello", origin=False, headers=auth)
        check("hello with the key: paired", h.get("device", {}).get("paired") is True and h["device"]["role"] == "user", h)

        st, _, hd = await call(tv, "GET", "/auth/device?next=/games.html", origin=False, headers=auth)
        check("the app signs in with its key and goes on to the page it asked for",
              st == 303 and hd.get("Location") == "/games.html" and "arcade_session" in hd.get("Set-Cookie", ""),
              (st, hd.get("Location")))
        st, out, _ = await call(tv, "GET", "/auth/status")
        check("status: the device's name, a regular user, a device",
              st == 200 and out.get("user") == "Parity TV" and out.get("role") == "user" and out.get("device") is True,
              out)
        st, _, _ = await call(tv, "GET", "/api/system")
        check("a regular-user device can't open the admin API", st == 403, st)
        st, out, _ = await call(tv, "POST", "/auth/password", {"current": "x", "password": "y" * 9})
        check("a device has no password to change", st == 403, st)

        st, d, _ = await call(a, "PUT", f"/api/devices/{dev_id}", {"role": "admin", "name": "Parity TV 2"})
        dev = next((x for x in d.get("devices", []) if x["id"] == dev_id), {})
        check("rename the device and make it an administrator", st == 200 and dev.get("role") == "admin" and
              dev.get("name") == "Parity TV 2", (st, d))
        st, _, _ = await call(tv, "GET", "/api/system")
        st2, out, _ = await call(tv, "GET", "/auth/status")
        check("... the device has the admin API at once, under its new name", st == 200 and out.get("user") == "Parity TV 2",
              (st, out))
        st, out, _ = await call(tv, "PUT", f"/api/devices/{dev_id}", {"role": "user"})
        check("a device can't change its own role", st == 400, (st, out))
        st, out, _ = await call(tv, "DELETE", f"/api/devices/{dev_id}")
        check("... nor unpair itself on the Devices page", st == 400, (st, out))
        st, out, _ = await call(a, "PUT", f"/api/devices/{dev_id}", {"name": "  "})
        check("an empty name is refused", st == 400, (st, out))
        await call(a, "PUT", f"/api/devices/{dev_id}", {"role": "user"})

        st, out, _ = await call(tv, "POST", "/api/pad-code", {})
        code = out.get("code") if isinstance(out, dict) else None
        check("the device can show a QR code for phones", st == 200 and code, (st, out))
        st, _, hd = await call(phone, "GET", f"/auth/qr/{code}", origin=False)
        check("a phone opening it is signed in to the controller", st == 303 and hd.get("Location") == "/pad.html",
              (st, hd.get("Location")))
        st, out, _ = await call(phone, "GET", "/auth/status")
        check("... as that device's controller", st == 200 and out.get("controller") is True and out.get("role") == "user",
              out)

        st, q, _ = await call(app, "POST", "/auth/pair", {"name": "Parity Stranger"}, origin=False)
        st, d, _ = await call(a, "GET", "/api/devices")
        handle = next(w["handle"] for w in d["waiting"] if w["name"] == "Parity Stranger")
        st, d, _ = await call(a, "POST", "/api/devices/refuse", {"handle": handle})
        check("turn a waiting device down: off the waiting list",
              st == 200 and not [w for w in d["waiting"] if w["name"] == "Parity Stranger"], d)
        st, out, _ = await call(app, "GET", f"/auth/pair/{q['request']}", origin=False)
        check("... the device learns it was turned down", out.get("status") == "refused", out)

        st, q, _ = await call(app, "POST", "/auth/pair", {"name": "Parity Phone"}, origin=False)
        await call(a, "POST", "/api/devices/pair", {"pin": q["pin"]})
        st, out, _ = await call(app, "GET", f"/auth/pair/{q['request']}", origin=False)
        key2 = out["key"]
        await call(app, "DELETE", "/auth/device", origin=False, headers={"Authorization": "Bearer nonsense"})
        st, d, _ = await call(a, "GET", "/api/devices")
        check("a wrong key unpairs nothing", {"Parity TV 2", "Parity Phone"} <= {x["name"] for x in d["devices"]}, d)
        await call(app, "DELETE", "/auth/device", origin=False, headers={"Authorization": "Bearer " + key2})
        st, d, _ = await call(a, "GET", "/api/devices")
        check("forgetting the arcade in the app unpairs it (its own key)",
              "Parity Phone" not in {x["name"] for x in d["devices"]}, d)

        st, d, _ = await call(a, "DELETE", f"/api/devices/{dev_id}")
        check("unpair the device", st == 200 and dev_id not in [x["id"] for x in d["devices"]], (st, d))
        st1, _, _ = await call(tv, "GET", "/auth/status")
        st2, _, _ = await call(phone, "GET", "/auth/status")
        check("... it is signed out at once, and so is the phone that joined through its QR code",
              st1 == 401 and st2 == 401, (st1, st2))
        st, h, _ = await call(app, "GET", "/auth/hello", origin=False, headers=auth)
        check("hello tells the app it is no longer paired", h.get("device") == {"paired": False}, h)
        st, _, hd = await call(stranger, "GET", "/auth/device", origin=False, headers=auth)
        check("signing in with the old key goes to /login?device=unpaired (the app knows that address)",
              st == 303 and hd.get("Location") == "/login?device=unpaired", (st, hd.get("Location")))
    finally:
        for s in (a, app, tv, phone, stranger):
            await s.close()


def passwd(*args, stdin=""):
    r = subprocess.run([PASSWD, *args], input=stdin, capture_output=True, text=True, timeout=60,
                       start_new_session=True)       # no terminal: getpass reads the passwords from stdin
    return r.returncode, (r.stdout + r.stderr).strip()


async def part_cli(admin, addr):
    s = session(addr)
    try:
        path = shutil.which(PASSWD)
        check(f"{PASSWD} is on the PATH as root, without sudo ({path})", bool(path), path)
        rc, out = passwd("--list")
        check("--list shows the accounts and their roles", rc == 0 and re.search(re.escape(admin.name) + r"\s+administrator", out),
              (rc, out))
        name, pw = new_name("parity-cli"), new_password()
        rc, out = passwd(name, "--user", stdin=f"{pw}\n{pw}\n")
        check("add a regular user (password asked twice)", rc == 0 and "New account" in out, (rc, out))
        rc, out = passwd("--list")
        check("... --list shows them as a regular user", re.search(re.escape(name) + r"\s+regular user", out), out)
        st, out, _ = await sign_in(s, name, pw)
        st2, _, _ = await call(s, "GET", "/api/users")
        check("... they sign in to the panel at once, as a regular user", st == 200 and out["role"] == "user" and st2 == 403,
              (st, out, st2))
        rc, out = passwd("--role", name, "admin")
        st, _, _ = await call(s, "GET", "/api/users")
        check("--role NAME admin: the admin API opens for their session at once", rc == 0 and st == 200, (rc, out, st))
        rc, out = passwd(name, stdin="one-password\nanother-password\n")
        check("two different passwords change nothing", rc != 0 and "differ" in out, (rc, out))
        st, _, _ = await call(s, "GET", "/auth/status")
        check("... and the session stays", st == 200, st)
        pw2 = new_password()
        rc, out = passwd(name, stdin=f"{pw2}\n{pw2}\n")
        st, _, _ = await call(s, "GET", "/auth/status")
        check("changing the password on the command line signs that account out", rc == 0 and "Password changed" in out
              and st == 401, (rc, out, st))
        roles = {ln[0]: ln[2:] for ln in login_lines()}
        check("... and keeps its role", roles.get(name, [None])[0] == "admin", roles.get(name))
        st, _, _ = await sign_in(s, name, pw2)
        check("... the new password works", st == 200, st)
        rc, out = passwd("--delete", name)
        st, _, _ = await call(s, "GET", "/auth/status")
        check("--delete NAME removes the account and ends its session", rc == 0 and st == 401, (rc, out, st))
        rc, out = passwd("--delete", "parity-nobody")
        check("--delete of an unknown name fails", rc != 0 and "No such account" in out, (rc, out))
        rc, out = passwd("--bogus")
        check("an unknown option prints the usage", rc != 0 and "Usage" in out, (rc, out))
    finally:
        await s.close()


async def part_firstadmin(admin, addr):
    lines = login_lines()
    first = next((ln for ln in lines if ln[0] == "admin"), None)
    if not first or "must-change" not in first:
        note("no admin/admin account waiting for its first sign-in here: part skipped")
        return
    s, other = session(addr), session(addr)
    try:
        st, out, _ = await sign_in(s, "admin", "admin")
        check("admin / admin signs in, and must choose a new password", st == 200 and out.get("mustChange") is True,
              (st, out))
        st, _, h = await call(s, "GET", "/")
        check("the main page goes to the change form", st == 302 and h.get("Location") == "/login?change=1",
              (st, h.get("Location")))
        st, _, h = await call(s, "GET", "/games.html")
        check("... any page, keeping where it was going",
              st == 302 and h.get("Location") == "/login?change=1&next=%2Fgames.html", (st, h.get("Location")))
        st, _, _ = await call(s, "GET", "/api/users")
        check("... the API answers 401", st == 401, st)
        st, out, _ = await call(s, "GET", "/auth/status")
        check("status says so (the sign-in page shows the change form)", st == 200 and out.get("mustChange") is True, out)
        st, out, _ = await call(s, "POST", "/auth/password", {"current": "admin", "password": "short"})
        check("a new password under 8 characters is refused", st == 400, (st, out))
        new = new_password()
        st, out, _ = await call(s, "POST", "/auth/password", {"current": "admin", "password": new})
        check("choose a new password", st == 200 and out.get("mustChange") is False, (st, out))
        st, _, _ = await call(s, "GET", "/")
        st2, _, _ = await call(s, "GET", "/api/users")
        check("... then the panel and the Admin Panel open", st == 200 and st2 == 200, (st, st2))
        line = next((ln for ln in login_lines() if ln[0] == "admin"), [])
        check("the account is an administrator without must-change now", line[2:] == ["admin"], line[2:])
        st, _, _ = await sign_in(other, "admin", "admin")
        st2, _, _ = await sign_in(other, "admin", new)
        check("admin / admin no longer works, the new password does", st == 401 and st2 == 200, (st, st2))
        note("the admin/admin line is put back as it was at the end")
    finally:
        await s.close()
        await other.close()


def tiny_png():
    raw = b"\x00" + b"\x1a\x8f\x5c\xff" * 4
    rows = raw * 4

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


async def part_appearance(admin, addr):
    a = await admin.session(addr)
    anon, user = session(addr), session(addr)
    try:
        st, before, _ = await call(anon, "GET", "/auth/appearance", origin=False)
        check("the appearance is public (the sign-in page shows it)", st == 200 and {"name", "accent", "logo", "icon"} <= set(before),
              (st, before))
        name, accent = "Parity Arcade " + secrets.token_hex(2), "#1a8f5c"
        st, out, _ = await call(a, "PUT", "/api/appearance", {"name": name, "accent": accent})
        check("set the name and the accent colour", st == 200 and out["name"] == name and out["accent"] == accent, (st, out))
        st, out, _ = await call(anon, "GET", "/auth/appearance", origin=False)
        st2, h, _ = await call(anon, "GET", "/auth/hello", origin=False)
        check("... the sign-in page and the app (hello) see them", out["name"] == name and out["accent"] == accent and
              h.get("name") == name and h.get("accent") == accent, (out, h))
        st, out, _ = await call(a, "PUT", "/api/appearance", {"accent": "red"})
        check("a colour that is not #rrggbb is refused", st == 400, (st, out))
        st, out, _ = await call(a, "PUT", "/api/appearance", {"name": "x" * 41})
        check("a name over 40 characters is refused", st == 400, (st, out))
        pn, pp = new_name("parity-app"), new_password()
        await call(a, "POST", "/api/users", {"name": pn, "role": "user", "password": pp})
        await sign_in(user, pn, pp)
        st, out, _ = await call(user, "PUT", "/api/appearance", {"name": "Hijacked"})
        st2, _, _ = await call(user, "GET", "/appearance.html")
        check("a regular user can't change it, nor open the page", st == 403 and st2 == 403, (st, st2))
        await call(a, "DELETE", f"/api/users/{pn}")

        png = tiny_png()
        st, out, _ = await call(a, "PUT", "/api/appearance/logo", data=png, headers={"Content-Type": "image/png"})
        check("upload a logo (PNG)", st == 200 and out.get("logo"), (st, out))
        st, body, h = await call(anon, "GET", out["logo"], origin=False)
        check("... served as the logo, as PNG, with scripts forbidden", st == 200 and body == png and
              h.get("Content-Type") == "image/png" and "sandbox" in h.get("Content-Security-Policy", ""), (st, dict(h)))
        st, body, h = await call(anon, "GET", out["icon"], origin=False)
        check("... and as the tab icon while there is no icon of its own", st == 200 and body == png, (st, h.get("Content-Type")))
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8" fill="#1a8f5c"/></svg>'
        st, out, _ = await call(a, "PUT", "/api/appearance/icon", data=svg, headers={"Content-Type": "image/svg+xml"})
        st2, body, h = await call(anon, "GET", out["icon"], origin=False)
        check("upload a tab icon (SVG): served as SVG in a sandbox", st == 200 and out.get("customIcon") is True and
              body == svg and h.get("Content-Type") == "image/svg+xml" and "sandbox" in h.get("Content-Security-Policy", ""),
              (st, out, dict(h)))
        st, out, _ = await call(a, "PUT", "/api/appearance/logo", data=b"not an image at all")
        check("a file that is no image is refused", st == 400, (st, out))
        st, out, _ = await call(a, "PUT", "/api/appearance/icon", data=b"\x89PNG\r\n\x1a\n" + b"\0" * (300 * 1024))
        check("an icon over 256 KB is refused", st == 413, (st, out))
        st, page, _ = await call(anon, "GET", "/login", origin=False)
        st2, js, _ = await call(anon, "GET", "/auth/appearance.js", origin=False)
        st3, _, _ = await call(anon, "GET", "/auth/tv.js", origin=False)
        check("the sign-in page loads the appearance (and the TV remote) without a session",
              st == 200 and b"/auth/appearance.js" in page and st2 == 200 and st3 == 200, (st, st2, st3))
        st, page, _ = await call(a, "GET", "/appearance.html")
        check("the Appearance page opens for an administrator", st == 200 and b"<html" in page.lower(), st)
        st, out, _ = await call(a, "DELETE", "/api/appearance/logo")
        st2, out2, _ = await call(a, "DELETE", "/api/appearance/icon")
        check("remove the logo and the icon", st == 200 and st2 == 200 and out2["logo"] is None and out2["customIcon"] is False,
              (st, out2))
        st, body, h = await call(anon, "GET", out2["icon"], origin=False)
        check("... the tab icon is the built-in joystick again, in the accent colour",
              st == 200 and h.get("Content-Type") == "image/svg+xml" and accent.encode() in body, (st, body[:80]))
        st, out, _ = await call(a, "PUT", "/api/appearance", {"name": before["name"], "accent": before["accent"]})
        check("put the name and colour back", st == 200 and out["name"] == before["name"] and out["accent"] == before["accent"],
              (st, out))
    finally:
        for s in (a, anon, user):
            await s.close()


async def part_about(admin, addr):
    a = await admin.session(addr)
    try:
        with open(VERSION) as f:
            current = f.read().strip()
        st, out, _ = await call(a, "GET", "/auth/status")
        dev = not current or current.startswith("$Format")
        check("About's version comes with the status (" + ("a development version: none" if dev else current) + ")",
              st == 200 and out.get("version") == (None if dev else current), out)
        put(VERSION, b"v1.4.0-2-gabc1234\n", mode=0o644)
        st, out, _ = await call(a, "GET", "/auth/status")
        st2, sysst, _ = await call(a, "GET", "/api/system")
        st3, h, _ = await call(a, "GET", "/auth/hello", origin=False)
        check("with a release's VERSION file: About, the System page and the app see it",
              out.get("version") == sysst.get("version") == h.get("version") == "v1.4.0-2-gabc1234", (out, sysst, h))
        st, page, _ = await call(a, "GET", "/")
        check("the main page has the About window's version line", st == 200 and b'id="about-version"' in page, st)
    finally:
        await a.close()


def es_pid():
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                if os.readlink(f"/proc/{name}/exe") in (ES_EXE, ES_EXE + " (deleted)"):
                    found.append(int(name))
            except OSError:
                pass
    return min(found) if found else None


async def es_answers():
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("http://127.0.0.1:1234/caps", timeout=aiohttp.ClientTimeout(total=2)) as r:
                return r.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return False


async def part_system(admin, addr):
    a = await admin.session(addr)
    user = session(addr)
    try:
        st, out, _ = await call(a, "GET", "/api/system")
        check("the System page's state: version, game, EmulationStation, where releases are checked",
              st == 200 and {"version", "game", "es", "releases", "updating", "interrupted", "previous", "repair",
                             "rolledBack"} <= set(out), (st, out))
        note(f"System: {out}")
        has_es = es_pid() is not None
        check("... EmulationStation " + ("runs" if has_es else "does not run here") + ", and it says so",
              out.get("es") is has_es, (out.get("es"), has_es))
        check("... releases come from the project's GitHub releases (the browser asks them)",
              str(out.get("releases", "")).startswith("https://api.github.com/repos/"), out.get("releases"))
        st, page, _ = await call(a, "GET", "/system.html")
        check("the System page opens for an administrator", st == 200 and b"restart-es" in page and b"poweroff" in page, st)
        pn, pp = new_name("parity-sys"), new_password()
        await call(a, "POST", "/api/users", {"name": pn, "role": "user", "password": pp})
        await sign_in(user, pn, pp)
        st, _, _ = await call(user, "GET", "/api/system")
        st2, _, _ = await call(user, "GET", "/system.html")
        st3, _, _ = await call(user, "POST", "/api/system/power", {"action": "reboot"})
        check("a regular user gets neither the page nor its API (nor a restart)", st == st2 == st3 == 403, (st, st2, st3))
        await call(a, "DELETE", f"/api/users/{pn}")
        st, out, _ = await call(a, "POST", "/api/system/power", {"action": "explode"})
        check("an unknown action is refused", st == 400, (st, out))
        st, out, _ = await call(a, "POST", "/api/system/power", {"action": "reboot"}, origin=False)
        check("a restart needs the page's own origin", st == 403, st)
        if not has_es:
            st, out, _ = await call(a, "POST", "/api/system/power", {"action": "restart-es"})
            check("Restart EmulationStation without EmulationStation: refused", st == 409, (st, out))
    finally:
        await a.close()
        await user.close()


async def part_restart_es(admin, addr):
    a = await admin.session(addr)
    try:
        st, out, _ = await call(a, "GET", "/api/system")
        if out.get("game") or not out.get("es"):
            note(f"not tried: game {out.get('game')}, EmulationStation {out.get('es')}")
            return
        old = es_pid()
        t0 = time.monotonic()
        st, out, _ = await call(a, "POST", "/api/system/power", {"action": "restart-es"})
        check("Restart EmulationStation: accepted", st == 200 and out.get("ok") is True, (st, out))
        gone = back = None
        while time.monotonic() - t0 < 120:
            pid = es_pid()
            if gone is None and pid != old:
                gone = time.monotonic() - t0
            if gone is not None and pid and pid != old and await es_answers():
                back = time.monotonic() - t0
                break
            await asyncio.sleep(0.5)
        check(f"... EmulationStation ended ({gone and round(gone, 1)} s) and answers again as a new process "
              f"({back and round(back, 1)} s)", gone is not None and back is not None, (old, es_pid()))
        st, out, _ = await call(a, "GET", "/api/system")
        check("... the System page sees it running again", out.get("es") is True and out.get("game") is False, out)
    finally:
        await a.close()


async def do_power(admin, addr, action):
    a = await admin.session(addr)
    try:
        st, out, _ = await call(a, "POST", "/api/system/power", {"action": action})
        check(f"{action}: accepted", st == 200 and out.get("ok") is True, (st, out))
    finally:
        await a.close()


async def do_pair(admin, addr, pin, make_admin):
    a = await admin.session(addr)
    try:
        st, d, _ = await call(a, "GET", "/api/devices")
        note(f"waiting: {[(w['name'], w['model'], w['ip'], w['left']) for w in d['waiting']]}")
        st, d, _ = await call(a, "POST", "/api/devices/pair", {"pin": pin})
        check(f"the code {pin} pairs a device", st == 200 and d.get("paired"), (st, d))
        if st != 200:
            return
        dev_id = d["paired"]["id"]
        if make_admin:
            st, d, _ = await call(a, "PUT", f"/api/devices/{dev_id}", {"role": "admin"})
            check("... made an administrator", st == 200, (st, d))
        for x in d["devices"]:
            note(f"device {x['id']}: {x['name']} ({x['model']}), {x['role']}, last from {x['ip']}")
    finally:
        await a.close()


async def do_devices(admin, addr):
    a = await admin.session(addr)
    try:
        st, d, _ = await call(a, "GET", "/api/devices")
        for x in d["devices"]:
            note(f"device {x['id']}: {x['name']} ({x['model']}), {x['role']}, seen {x['seen']} from {x['ip']}")
        for w in d["waiting"]:
            note(f"waiting: {w['name']} ({w['model']}) from {w['ip']}, {w['left']} s left")
    finally:
        await a.close()


async def do_unpair(admin, addr, dev_id, drop_empty):
    a = await admin.session(addr)
    try:
        st, d, _ = await call(a, "DELETE", f"/api/devices/{dev_id}")
        check(f"unpair {dev_id}", st == 200 and dev_id not in [x["id"] for x in d["devices"]], (st, d))
        if drop_empty and not d["devices"] and os.path.exists(DEVICES):
            os.remove(DEVICES)
            note("no device is paired any more: the devices file is removed, as before the first pairing")
    finally:
        await a.close()


PARTS = {"users": part_users, "lockout": part_lockout, "remember": part_remember, "devices": part_devices,
         "cli": part_cli, "firstadmin": part_firstadmin, "appearance": part_appearance, "about": part_about,
         "system": part_system, "restart-es": part_restart_es}


async def run(args, admin):
    if args[:1] == ["power"]:
        await do_power(admin, PART_ADDR["power"], args[1])
    elif args[:1] == ["pair"]:
        await do_pair(admin, PART_ADDR["pair"], args[1], "--admin" in args)
    elif args[:1] == ["unpair"]:
        await do_unpair(admin, PART_ADDR["unpair"], args[1], "--drop-empty" in args)
    elif args == ["devices"]:
        await do_devices(admin, PART_ADDR["devices-list"])
    else:
        for part in args or DEFAULT_PARTS:
            print(f"--- {part}", flush=True)
            await PARTS[part](admin, PART_ADDR[part])


def main():
    args = sys.argv[1:]
    known = set(PARTS) | {"power", "pair", "unpair", "devices"}
    if args and args[0] not in known or args[:1] == ["power"] and args[1:] not in (["reboot"], ["poweroff"]):
        sys.exit(__doc__)
    if os.geteuid() != 0:
        sys.exit("run as root (the login file is readable by root only)")
    saved = Saved()

    def stop(signum, _frame):
        raise SystemExit(f"stopped by signal {signum}")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    keep_devices = args[:1] in (["pair"], ["unpair"])      # those change the devices on purpose
    try:
        admin = Admin()
        asyncio.run(run(args, admin))
    finally:
        saved.restore(keep_devices=keep_devices)
    print("all passed" if not fails else f"{fails} FAILED", flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
