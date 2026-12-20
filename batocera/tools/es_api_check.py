#!/usr/bin/env python3
"""Exercise batocera/app/es_api.py against the EmulationStation running on this machine (Batocera) and print what it
answers. Read-only: it sends ES only GETs of /caps, /isIdle, /runningGame and /systems/..., plus GET /reloadgames
when --reload is given. Everything that would start, quit or change something is tested against a stand-in for
the HTTP layer (es_api._send) that answers /runningGame itself and swallows the rest, so nothing reaches ES; the
read-only routes still go to ES. Never quit_game(): it runs `hotkeygen --send exit`, which is Esc in ES's menus.

usage (on the Batocera machine, with es_api.py next to this file or in ../app):
  python3 es_api_check.py [--reload]
    --reload   also run reload_games() for real (ES rebuilds its lists and closes any menu open on its screen)
Exit code 1 when a check fails."""
import argparse
import contextlib
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for d in (HERE, os.path.join(HERE, "..", "app")):
    if os.path.isfile(os.path.join(d, "es_api.py")):
        sys.path.insert(0, d)
        break
import es_api  # noqa: E402

failures = []


def ok(cond, what, detail=""):
    print("%s %s%s" % ("ok  " if cond else "FAIL", what, (": " + detail) if detail else ""))
    if not cond:
        failures.append(what)
    return cond


def section(title):
    print("\n== " + title)


def timed(fn, *args, **kw):
    t = time.monotonic()
    r = fn(*args, **kw)
    return r, (time.monotonic() - t) * 1000


def raises(exc, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except exc as e:
        return str(e)
    except Exception as e:     # the wrong exception is a failure too
        return "WRONG %s: %s" % (type(e).__name__, e)
    return None


class Stand:
    """Stands in for es_api._send. /runningGame is answered here (`game` or none); read-only GETs of /systems...,
    /caps and /isIdle go to ES, through `patch` when one is given for the route; everything else is recorded in
    `sent` and answered with an empty 200, never sent."""

    def __init__(self, game=None, patch=None):
        self.real, self.game, self.patch, self.sent = es_api._send, game, patch or {}, []

    def __call__(self, method, path, body=None, timeout=es_api.TIMEOUT):
        route = path.partition("?")[0]
        if route == "/runningGame":
            if self.game:
                return 200, json.dumps(self.game).encode(), "application/json"
            return 201, b'{"msg":"NO GAME RUNNING"}', "application/json"
        if method == "GET" and (route.startswith("/systems") or route in ("/caps", "/isIdle")):
            answer = self.real(method, path, body, timeout)
            return self.patch[route](*answer) if route in self.patch else answer
        self.sent.append((method, path, body))
        return 200, b"", "text/html"


@contextlib.contextmanager
def stand_in(**kw):
    s = Stand(**kw)
    es_api._send = s
    try:
        yield s
    finally:
        es_api._send = s.real


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reload", action="store_true", help="also run reload_games() for real")
    args = ap.parse_args()
    print("es_api from %s, lock file %s" % (es_api.__file__, es_api.LOCK_FILE))

    section("connection")
    up, ms = timed(es_api.alive)
    if not ok(up, "alive()", "%.1f ms" % ms):
        print("EmulationStation does not answer on %s:%d; nothing more to check." % (es_api.HOST, es_api.PORT))
        return 1
    print("     caps(): %s" % es_api.caps())

    section("systems")
    systems, ms = timed(es_api.systems)
    print("     %d systems in %.1f ms" % (len(systems), ms))
    print("     %-14s %-7s %-10s %-10s %-11s %-8s %s" % ("name", "visible", "collection", "gamesystem", "groupsystem",
                                                          "group", "visible/total games"))
    for s in systems:
        print("     %-14s %-7s %-10s %-10s %-11s %-8s %s/%s" % (
            s["name"], s["visible"], s["collection"], s["gamesystem"], s["groupsystem"], s.get("group", ""),
            s.get("visibleGames"), s.get("totalGames")))
    ok(all(isinstance(s[k], bool) for s in systems for k in ("visible", "collection", "gamesystem", "groupsystem")),
       "the four flags are bool in every system")
    same = all((es_api.system(s["name"]) or {}).get("fullname") == s["fullname"] for s in systems)
    ok(same, "system(name) answers like systems() for every system")
    ok(es_api.system("no-such-system") is None, "system() of an unknown name is None (404)")
    odd = [s["name"] for s in systems if not s["name"].replace("_", "").replace("-", "").isalnum()]
    if odd:
        ok(all(es_api.system(n) is not None for n in odd), "names that need quoting work", ", ".join(odd))
    else:
        print("     (no loaded system name needs quoting)")
    groups = [s["name"] for s in systems if s["groupsystem"]]
    print("     group systems: %s" % (", ".join(groups) or "none"))

    section("games")
    played = {}
    for s in systems:
        if s["collection"]:
            continue
        g, ms = timed(es_api.games, s["name"])
        g = g or []
        ids = all(x["id"] == es_api.game_id(x["path"]) for x in g)
        bools = all(isinstance(x.get(k, False), bool) for x in g for k in ("favorite", "hidden", "kidgame"))
        ok(g and ids and bools, "games(%s)" % s["name"], "%d games in %.1f ms, ids %s MD5 of the paths, flags %s, "
           "systemName %s" % (len(g), ms, "are the" if ids else "are NOT the", "bool" if bools else "NOT bool",
                              ", ".join(sorted({x["systemName"] for x in g}))))
        for x in g:
            played.setdefault((x["systemName"], x["id"]), (s["name"], x))
    ok(es_api.games("no-such-system") is None, "games() of an unknown system is None (404)")
    for (_, _), (via, x) in sorted(played.items()):
        print("     %-12s via %-8s %s  %s%s" % (x["systemName"], via, x["id"], x["path"],
                                               "  (hidden)" if x.get("hidden") else ""))

    section("single games, local paths, media")
    media_keys = ("image", "thumbnail", "video", "marquee", "fanart", "manual", "titleshot", "boxart", "wheel")
    for (_, gid), (via, x) in sorted(played.items()):
        one = es_api.game(via, gid)
        local = es_api.game(via, gid, localpaths=True)
        ok(one is not None and one["path"] == x["path"], "game(%s, %s) finds %s" % (via, gid[:8], x["name"]))
        keys = [k for k in media_keys if k in (local or {})]
        if keys:
            ok(all(local[k].startswith("/") and not local[k].startswith("/systems/") for k in keys),
               "  localpaths=True gives files", ", ".join("%s=%s" % (k, local[k]) for k in keys[:2]))
            ok(all(x[k].startswith("/systems/") for k in keys if k in x), "  the list route gives API routes")
    ok(es_api.game(systems[0]["name"], "0" * 32) is None, "game() of an unknown id is None (404)")
    # A game list may name a file that is not there; ES then answers 200 with nothing, which media() makes None.
    tried = 0
    for via, x in played.values():
        for kind in ("thumbnail", "image"):
            if kind not in x or tried >= 6:
                continue
            tried += 1
            got, ms = timed(es_api.media, via, x["id"], kind)
            path = es_api.game(via, x["id"], localpaths=True)[kind]
            size = os.path.getsize(path) if os.path.isfile(path) else None
            ok((got is None) if size is None else (got is not None and len(got[0]) == size),
               "media(%s, %s, %s)" % (via, x["name"], kind), "%s, %s bytes in %.1f ms; %s" % (
                   got and got[1], got and len(got[0]), ms,
                   "the file is missing" if size is None else "the file has %d bytes" % size))
    if played:
        via, x = next(iter(played.values()))
        ok(es_api.media(via, x["id"], "no-such-media") is None, "media() of a missing kind is None")
    logo = es_api.logo(systems[0]["name"])
    print("     logo(%s): %s" % (systems[0]["name"], logo and (logo[1], len(logo[0]))))

    section("state")
    rg, ms = timed(es_api.running_game)
    print("     running_game(): %s (%.1f ms)" % (rg and (rg["systemName"], rg["path"]), ms))
    print("     is_idle(): %s" % es_api.is_idle())
    idle = rg is None
    if not idle:
        print("     A game runs: the launch pre-check and the stand-in tests below still send nothing to ES.")

    section("launch pre-check (nothing is started)")
    for (_, gid), (via, x) in sorted(played.items()):
        for hint in (via, None):
            try:
                g = es_api.check_launch(x["path"], hint)
                ok(g["id"] == gid, "check_launch(%s, %s): launchable" % (x["name"], hint))
            except es_api.NotLaunchable as e:
                ok(False, "check_launch(%s, %s)" % (x["name"], hint), str(e))
    text = raises(es_api.NotLaunchable, es_api.check_launch, "/userdata/roms/snes/no such game.sfc", "snes")
    ok(text and not text.startswith("WRONG"), "an unknown file is NotLaunchable", text or "")
    with stand_in() as s:
        for bad in ("roms/snes/x.sfc", "/userdata/roms/snes/x.sfc\n"):
            text = raises(ValueError, es_api.launch, bad)
            ok(text and not text.startswith("WRONG"), "launch(%r) is refused" % bad, text or "")
        ok(not s.sent, "  and nothing was sent")

    snes = next(((via, x) for via, x in played.values() if x["systemName"] == "snes"), None)
    if snes:
        def as_group(status, body, ctype):
            data = json.loads(body.decode("utf-8", "surrogateescape"))
            for sy in data:
                if sy["name"] == "snes":
                    sy["groupsystem"] = "true"
            data.append({"name": "sufami", "fullname": "SuFami Turbo", "visible": "false", "group": "snes",
                         "collection": "false", "gamesystem": "true", "groupsystem": "false", "totalGames": 1})
            return status, json.dumps(data).encode(), ctype
        with stand_in(patch={"/systems": as_group}) as s:
            text = raises(es_api.NotLaunchable, es_api.check_launch, snes[1]["path"], "snes")
            ok(text and "sufami" in text, "snes made a group parent (faked /systems): NotLaunchable", text or "")
            text = raises(es_api.NotLaunchable, es_api.launch, snes[1]["path"], "snes")
            ok(text and not text.startswith("WRONG"), "  launch() refuses it too", "")
            ok(not s.sent, "  and nothing was sent")

    section("what launch, input and messages would send (stand-in, nothing reaches ES)")
    first = next(iter(played.values()))[1] if played else None
    if first and idle:
        with stand_in() as s:
            g = es_api.launch(first["path"], first["systemName"])
            want = [("POST", "/launch", first["path"].encode("utf-8", "surrogateescape"))]
            ok(s.sent == want and g["id"] == first["id"], "launch() posts exactly the path to /launch", repr(s.sent))
            s.sent.clear()
            es_api.send_input(" B ")
            ok(s.sent == [("POST", "/input", b"b")], "send_input(' B ') posts b to /input", repr(s.sent))
            s.sent.clear()
            es_api.notify("hello")
            es_api.quit_es()
            ok([p for _, p, _ in s.sent] == ["/notify", "/quit"], "notify() and quit_es() go to /notify and /quit",
               repr(s.sent))
            ok(es_api.wait_started(first["path"], timeout=0) is None, "wait_started() is None while nothing runs")
    elif not idle:
        print("     skipped: a game runs")

    section("refused while a game runs (/runningGame faked to 200, nothing reaches ES)")
    if first:
        with stand_in(game=first) as s:
            calls = [("launch", es_api.launch, (first["path"],)), ("send_input", es_api.send_input, ("b",)),
                     ("notify", es_api.notify, ("x",)), ("message_box", es_api.message_box, ("x",)),
                     ("quit_es", es_api.quit_es, ()), ("reboot", es_api.reboot, ()),
                     ("power_off", es_api.power_off, ()), ("reload_games", es_api.reload_games, ()),
                     ("post /input", es_api.post, ("/input", "b")), ("post /launch", es_api.post, ("/launch", "x"))]
            for name, fn, a in calls:
                text = raises(es_api.GameRunning, fn, *a)
                ok(text and not text.startswith("WRONG"), name, text or "not refused")
            ok(not s.sent, "nothing was sent", repr(s.sent))
            g = es_api.wait_started(first["path"], timeout=0)
            ok(g is not None and g["id"] == first["id"], "wait_started() sees the (faked) game")
            ok(es_api.wait_stopped(timeout=0) is False, "wait_stopped() is False while it runs")
            s.sent.clear()
            es_api.notify("after the game", during_game=True)
            ok(len(s.sent) == 1, "notify(during_game=True) goes through", repr(s.sent))

    section("routes this client never sends, or only from their own function (nothing reaches ES)")
    with stand_in() as s:
        for what, fn, a in (("GET /restart", es_api.get, ("/restart",)), ("GET /shutdown", es_api.get, ("/shutdown",)),
                            ("GET /reloadgames", es_api.get, ("/reloadgames",)),
                            ("GET /quit?confirm=menu", es_api.get, ("/quit?confirm=menu",)),
                            ("POST /removegames/snes", es_api.post, ("/removegames/snes", "<gameList/>")),
                            ("send_input('jump')", es_api.send_input, ("jump",)),
                            ("notify('')", es_api.notify, ("",))):
            text = raises(ValueError, fn, *a)
            ok(text and not text.startswith("WRONG"), what + " is refused", text or "")
        ok(not s.sent, "nothing was sent", repr(s.sent))

    section("the reload guard (no reload is sent)")
    def hold(mode, seconds, ready):
        with es_api._guard(mode):
            ready.set()
            time.sleep(seconds)
    ready = threading.Event()
    t = threading.Thread(target=hold, args=("reload", 1.5, ready))
    t.start()
    ready.wait()
    _, ms = timed(es_api.systems)
    ok(ms > 1200, "a read waits while a reload holds the guard (same process)", "%.0f ms" % ms)
    t.join()
    ready = threading.Event()
    t = threading.Thread(target=hold, args=("reload", 1.5, ready))
    t.start()
    ready.wait()
    out = subprocess.run([sys.executable, "-c", "import sys, time; sys.path.insert(0, %r); import es_api; "
                          "t = time.monotonic(); es_api.systems(); print(round((time.monotonic() - t) * 1000))"
                          % os.path.dirname(es_api.__file__)], capture_output=True, text=True)
    t.join()
    ok(out.returncode == 0 and int(out.stdout.strip() or 0) > 1000,
       "a read in another process waits too", (out.stdout.strip() + " ms " + out.stderr.strip()).strip())
    def take(mode, **kw):
        with es_api._guard(mode, **kw):
            pass
    ready = threading.Event()
    t = threading.Thread(target=hold, args=("read", 1.5, ready))
    t.start()
    ready.wait()
    _, ms = timed(take, "reload")
    t.join()
    ok(ms > 1200, "a reload waits for a read in flight", "%.0f ms" % ms)
    ready = threading.Event()
    t = threading.Thread(target=hold, args=("reload", 1.5, ready))
    t.start()
    ready.wait()
    text = raises(es_api.EsBusy, take, "read", wait=0.3)
    t.join()
    ok(text and not text.startswith("WRONG"), "a read gives up with EsBusy after its wait", text or "")
    stop, reads = threading.Event(), [0]
    def reader():
        while not stop.is_set():
            es_api.systems()
            reads[0] += 1
    readers = [threading.Thread(target=reader) for _ in range(3)]
    for r in readers:
        r.start()
    time.sleep(0.5)
    _, ms = timed(take, "reload")
    stop.set()
    for r in readers:
        r.join()
    ok(ms < 1000 and reads[0] > 10, "a reload gets in between back-to-back reads of three threads",
       "%.0f ms, %d reads meanwhile" % (ms, reads[0]))
    _, ms = timed(es_api.systems)
    ok(ms < 1000, "reads are free again afterwards", "%.1f ms" % ms)

    if args.reload:
        section("reload_games() for real")
        if not idle:
            print("     skipped: a game runs")
        else:
            before = [(s["name"], s.get("totalGames")) for s in es_api.systems()]
            try:
                _, ms = timed(es_api.reload_games)
                ok(True, "reload_games()", "%.0f ms, %s" % (ms, es_api.last_reload))
            except es_api.EsError as e:
                ok(False, "reload_games()", "%s %s" % (e, es_api.last_reload))
            after = [(s["name"], s.get("totalGames")) for s in es_api.systems()]
            ok(after == before, "the same systems and counts afterwards", "" if after == before else repr(after))

    print("\n%d check(s) failed: %s" % (len(failures), ", ".join(failures)) if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
