"""Client for EmulationStation's built-in HTTP API on Batocera, for the panel's backend: systems and games, starting
and quitting games, the running game, menu input and messages on the arcade's screen.

ES serves the API on 127.0.0.1:1234 without any login, and this module only ever talks to that address. The server
listens on IPv4 only, so a "localhost" that resolves to ::1 is refused, and the machine's own network address gets a
403 unless ES's "public web access" switch is on. The panel must never turn that on: it would open these routes
(start, kill, reboot, delete ROMs) to the whole network. Everything here blocks, with short timeouts; control.py
calls it through run_blocking (run_in_executor). Standard library only.

The API has no safety rails, so the rules live here:
- ES runs some routes on its UI thread: /launch, /input, /reloadgames, /messagebox, /notify, /quit, /restart and
  /shutdown. During a game that thread waits for the emulator, so ES still answers 200 but queues the request and
  runs everything at once when the player leaves the game: a second game starts, the menu jumps, the machine
  reboots. These requests are refused here while /runningGame answers 200.
- POST /launch answers an empty 200 whether or not anything starts. launch() first checks that ES knows the game
  and can start it (check_launch), and wait_started() confirms the start through /runningGame.
- GET /restart REBOOTS the machine; GET /quit is the EmulationStation restart (its loop starts it again). Only
  reboot() and power_off() send /restart and /shutdown. /removegames (it deletes ROM files) and /quit?confirm=...
  (it builds a menu from the HTTP thread, racing ES's renderer) are never sent.
- /reloadgames rebuilds every system while the HTTP thread goes on answering from the same data, with no lock, so
  a read during a reload can touch freed memory and crash ES. While reload_games() runs, reads wait: in this
  process and in every other process that uses this module (a file lock).
- Systems without games are not loaded at all (not just hidden): ES answers 404 for them, and they appear only
  after a reload. 404 becomes None here.
- Booleans come as the strings "true"/"false" and are turned into bool. Everything else stays as ES sends it: game
  metadata are all strings (releasedate "not-a-date-time" when unknown, rating "0.000000", playcount "3").

Written against batocera-emulationstation 04b2a9e (Batocera 44). Check es-app/src/services/HttpServerThread.cpp
again when Batocera moves to a new ES."""
import contextlib
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse

try:
    import fcntl
except ImportError:            # not Linux (a syntax check on a PC): no lock between processes
    fcntl = None

HOST, PORT = "127.0.0.1", 1234
ROMS = "/userdata/roms"
TIMEOUT = 3.0                  # ES answers in milliseconds; a slow answer means it is busy or hung
LIST_TIMEOUT = 20.0            # a system with thousands of games is a few MB of pretty-printed JSON on a Pi
EMUKILL_TIMEOUT = 30.0         # /emukill waits up to 5 s for the game, then kills its processes one per second
READ_WAIT = 65.0               # how long a read waits for a running reload_games()
LOCK_FILE = os.environ.get("ES_API_LOCK", "/tmp/retropie-web-es-api.lock")

# The names ES's /input accepts: the keyboard entries of its input config. On Batocera "b" is OK and "a" is back.
INPUTS = ("up", "down", "left", "right", "a", "b", "x", "y", "start", "select", "pageup", "pagedown")

_SYSTEM_BOOLS = ("visible", "collection", "gamesystem", "groupsystem")
_GAME_BOOLS = ("favorite", "hidden", "kidgame")
_UI_ROUTES = ("/launch", "/input", "/reloadgames", "/messagebox", "/notify", "/quit", "/restart", "/shutdown",
              "/storage/event")
# Routes only their own function sends, because they need the handling it adds.
_OWNED = {"/restart": "reboot()", "/shutdown": "power_off()", "/reloadgames": "reload_games()"}

_held = threading.local()      # .mode: None, "read" or "reload" while this thread holds the reload guard
last_reload = {}               # what the last reload_games() saw, for es_api_check.py


class EsError(Exception):
    """EmulationStation answered something unexpected. The text is fit to show in the panel."""

    def __init__(self, text, status=None, body=None):
        super().__init__(text)
        self.status, self.body = status, body


class EsDown(EsError):
    """Nothing answers on 127.0.0.1:1234: ES is not running, is restarting or loading, or hangs. `sent` is True when
    the request went out and the answer did not come (it may still be carried out)."""

    def __init__(self, text, sent=False):
        super().__init__(text)
        self.sent = sent


class GameRunning(EsError):
    """Refused because a game runs: ES would hold the request until the game ends and then carry it out."""


class NotLaunchable(EsError):
    """ES does not know the game, or would not start it through its API."""


class InGroup(NotLaunchable):
    """ES knows the game, but lists it straight under a group system (a script in Ports' own folder; snes's own ROMs
    once sufami has games), and its /launch never looks there. `game` is the game as games() gives it, `system` the
    group's entry from systems() and `kids` the names of its other systems with games."""

    def __init__(self, text, game, system, kids):
        super().__init__(text)
        self.game, self.system, self.kids = game, system, kids


class EsBusy(EsError):
    """ES is reloading its game lists, or busy with something (scraping, hashing, an update) that a reload waits for."""


# ---- HTTP ------------------------------------------------------------------------------------------------------------

def _send(method, path, body=None, timeout=TIMEOUT):
    """One request on a fresh connection: (status, body bytes, content type). Every request of this module goes
    through here (es_api_check.py replaces it to test the refusals without sending anything)."""
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    headers = {"Connection": "close"}
    if body is not None:
        headers["Content-Type"] = "text/plain; charset=utf-8"
    try:
        try:
            conn.connect()
        except ConnectionRefusedError as e:
            raise EsDown("EmulationStation is not running: nothing answers on %s:%d." % (HOST, PORT)) from e
        except OSError as e:
            raise EsDown("EmulationStation does not take connections on %s:%d: %s" % (HOST, PORT, e)) from e
        try:
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            return r.status, r.read(), r.getheader("Content-Type", "")
        except TimeoutError as e:
            raise EsDown("EmulationStation did not answer %s %s within %g s." % (method, path, timeout), True) from e
        except (OSError, http.client.HTTPException) as e:
            raise EsDown("The connection to EmulationStation broke (%s %s): %s" % (method, path, e), True) from e
    finally:
        conn.close()


def _q(part):
    """One path segment, quoted: system names such as msx2+ exist, and ES decodes the path before matching."""
    return urllib.parse.quote(part, safe="")


def _request(method, path, body=None, timeout=TIMEOUT, during_game=False, owned=False):
    route, _, query = path.partition("?")
    if route.startswith("/removegames/"):
        raise ValueError("/removegames deletes ROM files; this client never sends it.")
    if route == "/quit" and query:
        raise ValueError("/quit?confirm=... opens a question on the arcade's screen from ES's HTTP thread; "
                         "this client never sends it.")
    if route in _OWNED and not owned:
        why = ": it reboots the machine; quit_es() restarts EmulationStation" if route == "/restart" else ""
        raise ValueError("%s %s is sent only by es_api.%s%s" % (method, route, _OWNED[route], why))
    with _guard("read" if route == "/launch" or route.startswith(("/systems", "/addgames/")) else None):
        if not during_game and (route in _UI_ROUTES or route.startswith("/addgames/")):
            _refuse_during_game(route)
        return _send(method, path, body, timeout)


def _parse(body, path):
    # Paths are bytes on Linux, and ES copies them into its JSON as they are: decode so that a name that is not
    # UTF-8 survives, and encode the same way when sending it back (launch, game_id).
    try:
        return json.loads(body.decode("utf-8", "surrogateescape"))
    except ValueError as e:
        raise EsError("EmulationStation sent something that is not JSON for %s." % path, 200, body) from e


def _get_json(path, timeout=TIMEOUT, missing=False):
    status, body, _ = _request("GET", path, timeout=timeout)
    if status == 404 and missing:
        return None
    if status != 200:
        raise EsError("EmulationStation answered %d to GET %s." % (status, path), status, body)
    return _parse(body, path)


def get(path, timeout=TIMEOUT):
    """GET any read route: (status, JSON or text). For routes this module has no function for."""
    status, body, ctype = _request("GET", path, timeout=timeout)
    return status, (_parse(body, path) if "json" in ctype else body.decode("utf-8", "replace"))


def post(path, body, timeout=TIMEOUT, during_game=False):
    """POST to any route: (status, JSON or text). UI-thread routes are refused during a game unless
    during_game=True (see the module text)."""
    if isinstance(body, str):
        body = body.encode("utf-8", "surrogateescape")
    status, raw, ctype = _request("POST", path, body, timeout, during_game)
    return status, (_parse(raw, path) if "json" in ctype else raw.decode("utf-8", "replace"))


# ---- the reload guard ------------------------------------------------------------------------------------------------

def _flock(fd, op, deadline, text):
    while True:
        try:
            fcntl.flock(fd, op | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise EsBusy(text)
            time.sleep(0.02)


@contextlib.contextmanager
def _guard(mode, wait=READ_WAIT):
    """mode "read": wait while a reload runs, and hold it off until done. mode "reload": stop new reads, wait until
    the reads in flight are done, and hold every new one off. File locks, so that other processes that use this
    module (the library helper) take part; flock locks belong to the open file, so threads take part as well. Two
    files: a read passes the gate (shared, for a moment) and then holds the lock (shared); a reload holds the gate
    (exclusive) first, so that back-to-back reads such as the library's warm job cannot keep it waiting forever,
    and then the lock (exclusive). Nested use in one thread is free."""
    have = getattr(_held, "mode", None)
    if mode is None or have == "reload" or (have == "read" and mode == "read"):
        yield
        return
    if have == "read":
        raise RuntimeError("reload_games() cannot run inside a read of the same thread")
    fds = []
    if fcntl is not None:
        try:
            for name in (LOCK_FILE + ".gate", LOCK_FILE):
                fds.append(os.open(name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600))
        except OSError:
            for fd in fds:     # no lock files possible: go on unguarded rather than fail every request
                os.close(fd)
            fds = []
    try:
        if fds:
            gate, lock = fds
            deadline = time.monotonic() + wait
            if mode == "read":
                busy = "EmulationStation is reloading its game lists; try again in a moment."
                _flock(gate, fcntl.LOCK_SH, deadline, busy)
                _flock(lock, fcntl.LOCK_SH, deadline, busy)
                os.close(gate)
                fds.remove(gate)
            else:
                busy = "EmulationStation's game lists are being read; the reload did not start."
                _flock(gate, fcntl.LOCK_EX, deadline, busy)
                _flock(lock, fcntl.LOCK_EX, deadline, busy)
        _held.mode = mode
        try:
            yield
        finally:
            _held.mode = None
    finally:
        for fd in fds:
            os.close(fd)       # closing a file releases its lock


# ---- reading ---------------------------------------------------------------------------------------------------------

def _bool(v):
    return v if isinstance(v, bool) else str(v).lower() == "true"


def _system(s):
    s = dict(s)
    for k in _SYSTEM_BOOLS:
        if k in s:
            s[k] = _bool(s[k])
    return s


def _game(g):
    g = dict(g)
    for k in _GAME_BOOLS:
        if k in g:
            g[k] = _bool(g[k])
    return g


def alive(timeout=1.0):
    """True when ES answers. Use this, not /tmp/emulationstation.ready: that file stays after ES quits or crashes,
    and is removed only by `S31emulationstation stop`."""
    try:
        return _request("GET", "/caps", timeout=timeout)[0] == 200
    except EsDown:
        return False


def caps():
    """{"Version": "44 2026/11/16 12:25", "SortName": false}: the Batocera version ES was built for."""
    return _get_json("/caps")


def systems():
    """Every system ES has loaded, as it lists them: name, fullname, hardwareType, manufacturer, releaseYear, theme,
    extensions, visible, group, collection, gamesystem, groupsystem, totalGames, visibleGames, favoriteGames,
    playedGames, hiddenGames, mostPlayedGame, logo (releaseYear, group, extensions and logo only when set).
    Collections (all, favorites, ...) are included, and so are the children of a group (visible False, group set),
    which the group system shows instead. Systems without games are missing: ES does not load them."""
    return [_system(s) for s in _get_json("/systems")]


def system(name):
    """One system as in systems(), or None when ES has not loaded it."""
    s = _get_json("/systems/" + _q(name), missing=True)
    return None if s is None else _system(s)


def games(name):
    """The system's games, from every subfolder, unsorted: id, path, name, systemName, and every metadata key that is
    set (desc, genre, image, thumbnail, video, marquee, releasedate, developer, publisher, players, favorite,
    hidden, playcount, lastplayed, ...). Hidden games are included. Media keys are API routes here (see game()).
    For a group system the children's games come too, each with its own systemName. None when ES has not loaded
    the system."""
    g = _get_json("/systems/%s/games" % _q(name), timeout=LIST_TIMEOUT, missing=True)
    return None if g is None else [_game(x) for x in g]


def game(name, gid, localpaths=False):
    """One game, or None. With localpaths=True the media keys are file paths (/userdata/roms/snes/images/...)
    instead of API routes; only this route and system() honour that. A group system's route also finds its
    children's games."""
    path = "/systems/%s/games/%s" % (_q(name), _q(gid))
    g = _get_json(path + ("?localpaths=true" if localpaths else ""), missing=True)
    return None if g is None else _game(g)


def game_id(path):
    """ES's id for a game: the MD5 of its path as ES stores it (the "path" of games())."""
    return hashlib.md5(path.encode("utf-8", "surrogateescape")).hexdigest()


def media(name, gid, kind):
    """(bytes, content type) of a game's image, thumbnail, marquee, video, ..., or None. ES sends the whole original
    file with no date or ETag; for a cache, read the file from game(..., localpaths=True) instead."""
    return _file("/systems/%s/games/%s/media/%s" % (_q(name), _q(gid), _q(kind)))


def logo(name):
    """(bytes, content type) of the system's logo in the current theme, or None."""
    return _file("/systems/%s/logo" % _q(name))


def _file(path):
    status, body, ctype = _request("GET", path, timeout=LIST_TIMEOUT)
    if status == 404 or (status == 200 and not body):      # 200 and nothing: ES could not read the file
        return None
    if status != 200:
        raise EsError("EmulationStation answered %d to GET %s." % (status, path), status, body)
    return body, ctype


def running_game():
    """The running game (as in games(): id, path, name, systemName, ...) or None. Decided by the status, not the body:
    ES answers 201 {"msg":"NO GAME RUNNING"} when none runs. ES sets it just before the emulator starts and clears
    it when the emulator has exited. It has no emulator or core."""
    status, body, _ = _request("GET", "/runningGame")
    if status == 201:
        return None
    if status != 200:
        raise EsError("EmulationStation answered %d to GET /runningGame." % status, status, body)
    return _game(_parse(body, "/runningGame"))


def is_idle():
    """True when no game, scraper, content download, hasher or update runs."""
    status, body, _ = _request("GET", "/isIdle")
    if status not in (200, 201):
        raise EsError("EmulationStation answered %d to GET /isIdle." % status, status, body)
    return status == 200


def _refuse_during_game(route):
    g = running_game()
    if g is not None:
        raise GameRunning("A game is running (%s). EmulationStation would hold %s until it ends and then carry it "
                          "out, so it was not sent." % (g.get("name") or g.get("path"), route))


# ---- starting and quitting games -------------------------------------------------------------------------------------

def _check_path(path):
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("A game is started by its absolute path, as games() gives it: %r" % (path,))
    if "\n" in path or "\r" in path:
        # ES compares the body with its paths untrimmed: a trailing newline starts nothing, silently.
        raise ValueError("The game path has a line break: %r" % (path,))


def _find(path, hint, loaded):
    """The game ES has at `path`, looked up by its id: in the hinted system, the system named by its ROM folder,
    then every loaded system (a few cheap requests; the ROM may live outside /userdata/roms). Never in a
    collection: ES lists collection entries under the collection's name, which /launch does not take."""
    gid, tried = game_id(path), set()
    parts = os.path.normpath(path).split("/")
    folder = parts[3] if path.startswith(ROMS + "/") and len(parts) > 4 else None
    real = [s["name"] for s in loaded if not s["collection"]]
    for name in [hint, folder] + real:
        if name in real and name not in tried:
            tried.add(name)
            g = game(name, gid)
            if g is not None:
                return g
    return None


def check_launch(path, system=None):
    """The game at `path` if launch() can start it, else NotLaunchable with the reason; nothing is started.
    `system` is a hint where to look first (the panel's system id). ES's /launch looks only in loaded systems
    that are game systems, not collections and not group systems, and answers 200 either way. A real system becomes
    a group as soon as another system in its group has games (snes with sufami, satellaview, sgb or snes-msu1; nes
    with fds; megadrive with sega32x, pico or megadrive-msu; c64, jaguar, lcdgames, ports, windows): from then on
    its own games never start through the API (InGroup, which names the game and the group: bat_outside starts them
    another way). A game in a child system (sufami, prboom, ...) still starts."""
    _check_path(path)
    with _guard("read"):
        loaded = systems()
        g = _find(path, system, loaded)
        if g is None:
            raise NotLaunchable("EmulationStation does not know %s. It loads a system only when it has games and sees "
                                "files added later only after its game lists are reloaded." % path)
        by_name = {s["name"]: s for s in loaded}
        own = by_name.get(g.get("systemName"))
        if own is None:
            raise NotLaunchable("EmulationStation lists %s under %s, which it has not loaded."
                                % (g.get("name"), g.get("systemName")))
        if own["groupsystem"]:
            kids = sorted(s["name"] for s in loaded if s.get("group") == own["name"] and s["name"] != own["name"]
                          and s.get("totalGames", 0) > 0)
            raise InGroup("EmulationStation cannot start %s games from outside: other systems in its group have "
                          "games (%s), so it treats %s as a group, and its web API skips groups. Nothing would "
                          "start." % (own.get("fullname", own["name"]), ", ".join(kids) or "?", own["name"]),
                          g, own, kids)
        if own["collection"] or not own["gamesystem"]:
            raise NotLaunchable("%s is not a game system in EmulationStation." % own.get("fullname", own["name"]))
        return g


def launch(path, system=None):
    """Ask ES to start the game at `path` (exactly the "path" from games()) and return the game (check_launch).
    It returns at once: ES plays its launch animation and runs the emulator itself, with the controller settings
    only it provides, so never run batocera-launch directly. Confirm the start with wait_started(path); ES may
    instead be asking something on the arcade's screen (missing BIOS: CheckBiosesAtLaunch is on by default; a file
    type the chosen core does not take), and then waits for a controller. Refused during a game: ES would queue the
    launch and start it when the running game ends."""
    _check_path(path)
    with _guard("read"):       # the check and the launch both walk ES's systems: no reload in between
        _refuse_during_game("/launch")
        g = check_launch(path, system)
        status, body, _ = _request("POST", "/launch", path.encode("utf-8", "surrogateescape"), during_game=True)
    if status != 200:
        raise EsError("EmulationStation answered %d to POST /launch." % status, status, body)
    return g


def wait_started(path, timeout=20.0, interval=0.5):
    """The running game once /runningGame shows the game at `path`; None if it has not started within `timeout`
    seconds (a question on the arcade's screen, a missing emulator, or another game started meanwhile)."""
    want, deadline = os.path.normpath(path), time.monotonic() + timeout
    while True:
        g = running_game()
        if g is not None and os.path.normpath(g.get("path", "")) == want:
            return g
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)


def wait_stopped(timeout=10.0, interval=0.5):
    """True once no game runs (ES clears it after the emulator has exited and the game's stop scripts ran)."""
    deadline = time.monotonic() + timeout
    while running_game() is not None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True


def _hotkey_exit():
    # Batocera's hotkey daemon turns "exit" into the running emulator's own quit key: a clean exit that saves SRAM,
    # and the call returns at once. In ES's context the same action is Esc (back), so it is sent only after
    # /runningGame said a game runs, as batocera-es-swissknife does.
    try:
        subprocess.run([shutil.which("hotkeygen") or "/usr/bin/hotkeygen", "--send", "exit"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def quit_game(timeout=10.0):
    """End the running game; True once none runs, False if it is still running. First the clean way (`hotkeygen
    --send exit`, the emulator's own quit), then, after `timeout` seconds, GET /emukill: that sends the same exit,
    waits 5 s and kills the emulator's processes, holding the request meanwhile."""
    if running_game() is None:
        return True
    if _hotkey_exit() and wait_stopped(timeout):
        return True
    if running_game() is None:
        return True
    _request("GET", "/emukill", timeout=EMUKILL_TIMEOUT)
    return wait_stopped(10.0)


# ---- reloading the game lists ----------------------------------------------------------------------------------------

def reload_games(timeout=60.0):
    """Make ES read its systems and game lists again (as "Update gamelists" does, without the question), for example
    after the first ROM was copied into a system ES has not loaded. It also closes any menu open on the arcade's
    screen, and ES saves changed game lists into the ROM folders first. Rare by design; never on a timer.

    ES rebuilds the lists on its UI thread while its HTTP thread keeps reading them unlocked, and it tells nobody
    when it is done. So: wait until no read of this module is in flight, hold new reads off, ask, wait a settle time
    that grows with the number of games, then poll /systems (between the old lists going and the new ones coming it
    is empty) until two answers half a second apart agree. Refused during a game (ES would queue it) and while ES is
    not idle (during a scrape or hash ES asks on screen instead of reloading)."""
    started = time.monotonic()
    deadline = started + timeout
    with _guard("reload", wait=timeout):
        _refuse_during_game("/reloadgames")
        if not is_idle():
            raise EsBusy("EmulationStation is busy (scraping, hashing, downloading or updating); its game lists were "
                         "not reloaded.")
        before = systems()
        count = sum(s.get("totalGames", 0) for s in before if not s["collection"])
        settle = min(1.0 + count / 4000.0, 10.0)
        status, body, _ = _request("GET", "/reloadgames", owned=True, during_game=True)
        if status != 200:
            raise EsError("EmulationStation answered %d to GET /reloadgames." % status, status, body)
        last_reload.clear()
        last_reload.update(games_before=count, settle=settle, probes=[])
        time.sleep(settle)
        last = None
        while True:
            try:
                now = [(s["name"], s.get("totalGames")) for s in systems()]
            except EsDown:
                now = None     # ES died or hung on the reload: keep looking until the deadline
            # (seconds since the start, systems listed or None when ES did not answer)
            last_reload["probes"].append((round(time.monotonic() - started, 2), None if now is None else len(now)))
            if now and now == last:
                last_reload["seconds"] = round(time.monotonic() - started, 2)
                return
            last = now or None
            if time.monotonic() >= deadline:
                raise EsBusy("EmulationStation did not finish reloading its game lists within %g s." % timeout)
            time.sleep(0.5)


# ---- menus, messages, power ------------------------------------------------------------------------------------------

def send_input(name):
    """Press and release one button in ES's menus: up, down, left, right, a, b, x, y, start, select, pageup,
    pagedown. On Batocera "b" is OK and "a" is back. ES sends press and release together, so nothing can be held
    (a held direction is repeated by the caller). Never during a game: ES would queue the presses and run them in a
    burst when the game ends."""
    key = str(name).strip().lower()
    if key not in INPUTS:
        raise ValueError("EmulationStation has no input %r; it takes %s." % (name, ", ".join(INPUTS)))
    status, body, _ = _request("POST", "/input", key.encode())
    if status != 200:
        raise EsError("EmulationStation answered %d to POST /input %s." % (status, key), status, body)


def _message(route, text, during_game):
    if not text:
        raise ValueError("an empty message")    # ES answers 400 to an empty body
    status, body, _ = _request("POST", route, str(text).encode("utf-8", "replace"), during_game=during_game)
    if status != 200:
        raise EsError("EmulationStation answered %d to POST %s." % (status, route), status, body)


def notify(text, during_game=False):
    """A short notification on the arcade's screen, gone by itself. During a game it would only show after the game
    ends, so it is refused then unless during_game=True."""
    _message("/notify", text, during_game)


def message_box(text, during_game=False):
    """A message box with an OK button on the arcade's screen. It stays until someone presses OK there (or
    send_input("b")), so use it only when someone is at the arcade."""
    _message("/messagebox", text, during_game)


def _fire(route, timeout):
    # ES runs the quit/reboot/shutdown event scripts before it answers, so a slow script can outlast the timeout.
    # The request was delivered by then: a timeout of the route itself counts as accepted. The check for a running
    # game comes first, on its own: when ES does not answer that (hung), the route was never sent, and that is EsDown
    # with sent False, not a request taken. A refused connection is EsDown too.
    try:
        _refuse_during_game(route)
    except EsDown as e:
        raise EsDown(str(e)) from e
    try:
        status, body, _ = _request("GET", route, timeout=timeout, owned=True, during_game=True)
    except EsDown as e:
        if e.sent:
            return
        raise
    if status != 200:
        raise EsError("EmulationStation answered %d to GET %s." % (status, route), status, body)


def quit_es(timeout=3.0):
    """Restart EmulationStation: GET /quit ends ES cleanly (it saves the game lists), and Batocera's
    emulationstation-standalone loop starts it again, which also reloads es_input.cfg. Returns once ES has the
    request; the port closes when ES exits and answers again when the new ES has loaded its systems (watch ES's pid
    to tell the two apart). Never GET /restart for this: it reboots the machine. Refused during a game: ES would
    quit only when the game ends."""
    _fire("/quit", timeout)


def reboot(timeout=2.0):
    """Reboot the machine through ES (GET /restart): ES saves, runs its reboot scripts and reboots. Refused during
    a game, when ES would reboot only once the game ends: quit the game first, or use
    `batocera-es-swissknife --reboot`."""
    _fire("/restart", timeout)


def power_off(timeout=2.0):
    """Power the machine off through ES (GET /shutdown, added by Batocera 44). Refused during a game, like reboot()."""
    _fire("/shutdown", timeout)
