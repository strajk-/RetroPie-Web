"""Batocera: the games group of arcade_platform.INTERFACE: what runs, starting and quitting games, the commands for a
running game, restarting EmulationStation. Runs on Batocera's own Python (3.14), standard library plus es_api.

What runs is read from /proc rather than asked from EmulationStation: ES's HTTP API is gone while ES restarts, and
it keeps answering while ES's UI waits for a game. A game runs exactly while Batocera's launcher runs. ES starts every
game, RetroArch or a standalone emulator, as `batocera-launch -system S -rom PATH ...` through the shell and waits for
it, and the launcher runs the gameStart scripts, the emulator and then the gameStop scripts. Its /proc cmdline is
clean argv (the shell has undone ES's escaping of the path), so the system and the ROM come from there. The games
ES's API cannot start (those listed straight under a group system) run the same launcher, started by bat_outside
with ES away meanwhile, so all of this holds for them too.

Who has the screen (display_owner) cannot be read from the kernel: the compositor (Xorg, or labwc on a Pi) is the DRM
master the whole time. So it is put together from processes and the API: a game once the launcher's program has run
for a second, EmulationStation once it answers and no game runs (ES opens its API only when it has loaded), else
nobody. control.py's busy steps (starting, quitting, restarting ES) wait on that.

Commands for a running game (save state, quit, ...): control.py sends RetroArch's network command itself. When the
game is not RetroArch, or RetroArch does not listen for network commands, game_command() hands the matching action to
Batocera's hotkey daemon (`hotkeygen --send`), which turns it into the running emulator's own keys. Quitting that way
is the emulator's clean exit (SRAM is saved, the gameStop scripts run); a game that has not closed after QUIT_GRACE
seconds is ended by force.

EmulationStation itself: its program is /usr/bin/emulationstation, started by the emulationstation-standalone loop,
which starts it again whenever it quits. Restarting it is GET /quit (es_api.quit_es), never /restart: that reboots."""
import asyncio
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time

import es_api

log = logging.getLogger("arcade-control")

LAUNCHER = "batocera-launch"     # its /proc comm: a script keeps its file name (exactly 15 characters, not cut)
ES_EXE = "/usr/bin/emulationstation"
ES_LOOP = "emulationstation-standalone"        # the bash loop that starts ES again when it quits
ES_LOOP_FLAG = "/var/run/emulationstation-standalone"   # the loop goes on while this exists
ES_INIT = "/etc/init.d/S31emulationstation"
LAUNCH_LOG = "/userdata/system/logs/es_launch_stdout.log"   # ES sends the launcher's output here, new at each start
RA_CMD_PORT = 55355              # RetroArch's network commands (the installer turns them on in batocera.conf)

START_WAIT = 10.0                # seconds from POST /launch until the game must run (it takes about 1 s)
UP_WAIT = 10.0                   # then until its emulator is on screen (about 2 s on the VM); still starting = ok
ON_SCREEN_AFTER = 1.0            # seconds the program has run before the game counts as on screen
QUIT_WAIT = 15.0                 # seconds a game running at a launch gets to close
QUIT_GRACE = 8.0                 # seconds after QUIT until a game that is still running is ended by force
TERM_GRACE = 3.0                 # then from SIGTERM to SIGKILL
ES_ANSWER_WAIT = 10.0            # seconds ES gets to answer GET /quit (it opens its port only after loading)
ES_QUIT_WAIT = 20.0              # seconds ES gets to end after it took /quit (it saves its game lists first)
ES_COMM = "emulationstatio"      # what control.py takes as EmulationStation's display_owner() (comm cut to 15)
OUTSIDE_WAIT = 200.0             # seconds a launch waits for ES to come back after a game bat_outside started

NO_GAME = {"system": None, "emulator": None, "rom": None}
HOOK_PHASES = ("gameStart", "gameStop")     # batocera-launch runs each script as `SCRIPT gameStart|gameStop SYSTEM ...`
# what batocera-launch runs as its own children while it sets a game up (seen on the VM), by /proc comm
LAUNCH_HELPERS = {"batocera-resolu", "batocera-evmapy", "glxinfo"}
CLOSED_AT_ONCE = ("The game closed again at once: its emulator did not start it. Batocera logs why in "
                  "/userdata/system/logs/es_launch_stderr.log.")

try:
    TICKS = os.sysconf("SC_CLK_TCK")         # the unit of a process's start time in /proc/PID/stat
except (AttributeError, ValueError, OSError):  # not Linux (a syntax check on a PC)
    TICKS = 100

# RetroArch's network command -> the hotkey daemon's action for it (Batocera's hotkeys.keys names)
HOTKEYS = {"QUIT": "exit", "SAVE_STATE": "save_state", "LOAD_STATE": "restore_state",
           "STATE_SLOT_PLUS": "next_slot", "STATE_SLOT_MINUS": "previous_slot", "MENU_TOGGLE": "menu",
           "RESET": "reset", "PAUSE_TOGGLE": "pause"}

# Batocera's system names -> the RetroPie ids the pages know (www/platforms.js LAYOUT_FOR and SYSTEM_NAMES), where
# the drawing fits the core Batocera runs there by default. Names Batocera shares with RetroPie need no entry. Left
# out on purpose: neogeocd (NeoCD core: no coin, the neogeo drawing says SELECT inserts one), sc3000 and xegs (MAME,
# keyboard computers), naomi / atomiswave and the other arcade boards (Flycast and others, not FBNeo's buttons).
PANEL_SYSTEMS = {
    "fbneo": "fba",                      # FinalBurn Neo
    "mame": "mame-libretro",             # MAME 2003-Plus (mame078plus), MAME 2003's buttons
    "lynx": "atarilynx",
    "colecovision": "coleco",
    "msx1": "msx", "msx2": "msx", "msx2+": "msx", "msxturbor": "msx",
    "megacd": "segacd",
    "pcenginecd": "pcengine", "supergrafx": "pcengine",          # the same pad, Beetle PCE / SuperGrafx
    "gb2players": "gb", "gbc2players": "gbc",                    # TGB Dual: a Game Boy pad per player
    "sgb": "gb", "sgb-msu1": "gb",                               # Game Boy games, the Game Boy's buttons
    "snes-msu1": "snes", "sufami": "snes", "satellaview": "snes",
    "megadrive-msu": "megadrive",
    "multivision": "sg1000",
}


def _outside():
    """bat_outside, which imports this module: imported when first needed."""
    import bat_outside
    return bat_outside


# ---------------------------------------------------------------------------------------------- /proc
def _procs():
    """Every live process: {pid: (comm, ppid, start time in clock ticks)}. Zombies are left out."""
    out = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/" + name + "/stat", "rb") as f:
                data = f.read()
        except OSError:
            continue
        # "pid (comm) state ppid ...": comm may hold spaces and brackets, so split after the last ")"
        close = data.rfind(b")")
        rest = data[close + 2:].split()
        if len(rest) < 20 or rest[0] == b"Z":
            continue
        out[int(name)] = (data[data.find(b"(") + 1:close].decode("utf-8", "replace"), int(rest[1]), int(rest[19]))
    return out


def _launcher(procs):
    """The running launcher's pid (the newest one, as `pgrep -n` and Batocera's own scripts pick it), or None. A
    child it forks to start a program carries its name until the exec: that one is not the launcher."""
    found = [(start, pid) for pid, (comm, ppid, start) in procs.items()
             if comm == LAUNCHER and procs.get(ppid, ("",))[0] != LAUNCHER]
    return max(found)[1] if found else None


def _children(procs):
    kids = {}
    for pid, (_, ppid, _) in procs.items():
        kids.setdefault(ppid, []).append(pid)
    return kids


def _descendants(procs, pid):
    """pid's descendants, children first, then grandchildren and so on."""
    kids, out, todo = _children(procs), [], [pid]
    while todo:
        nxt = []
        for p in todo:
            for c in sorted(kids.get(p, ())):
                out.append(c)
                nxt.append(c)
        todo = nxt
    return out


def _cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            raw = f.read()
    except OSError:
        return []
    # paths are bytes: keep any that are not UTF-8 as they are (the same decoding es_api uses)
    return [a.decode("utf-8", "surrogateescape") for a in raw.split(b"\0")[:-1]]


def _args(argv, names):
    """{"-system": "snes", ...}: the value after each of the options `names`."""
    out = {}
    for i, a in enumerate(argv[:-1]):
        if a in names and a not in out:
            out[a] = argv[i + 1]
    return out


def _alive(pid, start):
    """True while the process pid that started at `start` lives (not a new process that got the same pid)."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            data = f.read()
    except OSError:
        return False
    rest = data[data.rfind(b")") + 2:].split()
    return len(rest) >= 20 and rest[0] != b"Z" and int(rest[19]) == start


def _uptime():
    try:
        with open("/proc/uptime", "rb") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def _age(start, up=None):
    """Seconds since a process with this start time (clock ticks after boot) started."""
    return (_uptime() if up is None else up) - start / TICKS


def _phase(pid):
    """The phase ("gameStart" or "gameStop") when pid is one of the game scripts (/userdata/system/scripts) the
    launcher runs before and after the emulator, else None. By its arguments: a script's comm is its own file name,
    whatever it is called."""
    argv = _cmdline(pid)            # [script, phase, ...], [interpreter, script, phase, ...] or "#!/bin/sh -e"
    return next((a for a in argv[1:4] if a in HOOK_PHASES), None)


def _kids(procs, launcher):
    return [p for p, (_, ppid, _) in procs.items() if ppid == launcher]


def _program(procs, launcher):
    """What the launcher runs the game with (the emulator, or the shell of a script game) once it has run for
    ON_SCREEN_AFTER seconds: the launcher's newest child that has, and is none of the game scripts, the bezel it
    draws around standalone emulators (batocera-bezel-overlay) and the tools it runs while it sets the game up
    (LAUNCH_HELPERS; anything else of that kind ends well within a second). None before (its first two seconds or
    so) and after the program has ended."""
    up = _uptime()
    kids = [p for p in _kids(procs, launcher)
            if _age(procs[p][2], up) >= ON_SCREEN_AFTER and procs[p][0] not in LAUNCH_HELPERS
            and not procs[p][0].startswith("batocera-bezel") and _phase(p) is None]
    return max(kids, key=lambda p: procs[p][2]) if kids else None


def _stopping(procs, launcher):
    """True while the launcher runs its gameStop scripts: the game is over."""
    return any(_phase(p) == "gameStop" for p in _kids(procs, launcher))


def _on_screen(procs, launcher):
    return _program(procs, launcher) is not None


# ---------------------------------------------------------------------------------------------- what runs
def game_running():
    """True while a game runs: Batocera's launcher runs (any emulator; also while its game scripts run). Also looks
    after a game started with EmulationStation away (bat_outside.watchdog: one stat when there is none)."""
    _outside().watchdog()
    want = LAUNCHER.encode() + b"\n"
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                fd = os.open("/proc/" + name + "/comm", os.O_RDONLY)
            except OSError:
                continue
            try:
                if os.read(fd, 32) == want:
                    return True
            except OSError:
                pass
            finally:
                os.close(fd)
    return False


def _emulator(procs, launcher, args):
    """What runs the game: "libretro/<core>" for RetroArch (from its -L), else the emulator the launcher was told to
    use, else the program it started. None while it has not started one yet (its first two seconds or so)."""
    descendants = _descendants(procs, launcher)
    for pid in descendants:
        if procs[pid][0] == "retroarch":
            core = _args(_cmdline(pid), ("-L",)).get("-L")
            if core:
                core = os.path.basename(core)
                return "libretro/" + (core[:-len("_libretro.so")] if core.endswith("_libretro.so") else core)
            return "libretro"
    if args.get("-emulator"):
        return args["-emulator"] + ("/" + args["-core"] if args.get("-core") else "")
    prog = _program(procs, launcher)
    return procs[prog][0] if prog is not None else None


def _stem(path):
    if not path:
        return None
    return os.path.splitext(os.path.basename(path.rstrip("/")))[0] or None


def _api_game():
    """ES's running game, or None. Short timeout: game_info() is called on the panel's event loop."""
    try:
        status, game = es_api.get("/runningGame", timeout=1.0)
    except es_api.EsError:
        return None
    return game if status == 200 and isinstance(game, dict) else None


def game_info():
    """{"system", "emulator", "rom"} of the running game: Batocera's system name, the emulator ("libretro/snes9x",
    or a standalone emulator's program), the ROM file's name without its extension. From the launcher's command
    line; from ES's /runningGame when that lacks them."""
    procs = _procs()
    launcher = _launcher(procs)
    if launcher is None:
        return dict(NO_GAME)
    args = _args(_cmdline(launcher), ("-system", "-rom", "-emulator", "-core"))
    system, rom = args.get("-system"), args.get("-rom")
    if not system or not rom:
        game = _api_game() or {}
        system, rom = system or game.get("systemName"), rom or game.get("path")
    return {"system": system or None, "emulator": _emulator(procs, launcher, args), "rom": _stem(rom)}


def panel_system(sid):
    return PANEL_SYSTEMS.get(sid, sid)


def display_owner():
    """Who has the screen, as control.py's game_on_screen() and es_on_screen() read it: the program of the running
    game ("retroarch", ...) once it has run for ON_SCREEN_AFTER seconds; ES_COMM when no game runs and ES answers
    that none does; "" for neither (a game starting or ending, ES restarting or still loading its game lists). Never
    None: the kernel's DRM master is always the compositor here, and by processes alone ES's restart would look
    finished as soon as its new process exists (0.5 s after the old one quit, seconds before it can be used), a gap
    shorter than the busy step's half-second look can be sure to see. Not for the event loop: it may wait 1 s for
    ES."""
    procs = _procs()
    launcher = _launcher(procs)
    if launcher is not None:
        prog = _program(procs, launcher)
        return "" if prog is None else procs[prog][0] or LAUNCHER
    if es_pid() is None:
        return ""
    try:
        status, _ = es_api.get("/runningGame", timeout=1.0)
    except es_api.EsError:
        return ""                   # not answering: restarting, loading, or hung
    return ES_COMM if status == 201 else ""


def es_pid():
    """EmulationStation's pid: the process running /usr/bin/emulationstation. Never by name: the
    emulationstation-standalone loop around it has the same 15-character comm."""
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                exe = os.readlink("/proc/" + name + "/exe")
            except OSError:
                continue
            if exe in (ES_EXE, ES_EXE + " (deleted)"):
                found.append(int(name))
    if len(found) > 1:              # ES forking to start a game: the child runs ES's program for a moment
        procs = _procs()
        found = [p for p in found if procs.get(p, ("", 0, 0))[1] not in found] or found
    return min(found) if found else None


def _es_loop_running():
    if not os.path.exists(ES_LOOP_FLAG):
        return False
    for name in os.listdir("/proc"):
        if name.isdigit() and any(os.path.basename(a) == ES_LOOP for a in _cmdline(int(name))[:2]):
            return True
    return False


# ---------------------------------------------------------------------------------------------- starting a game
def _launch_log_time():
    try:
        return os.stat(LAUNCH_LOG).st_mtime
    except OSError:
        return 0.0


def _quit_running():
    """The game that runs now closes (es_api: the hotkey daemon's exit, then /emukill); True once none runs. With ES
    away (a game bat_outside started) the exit goes to the hotkey daemon straight, and a game that does not close
    is ended by force, as after the game menu's Back to menu."""
    try:
        es_api.quit_game()
    except es_api.EsDown:
        procs = _procs()
        launcher = _launcher(procs)
        if launcher is not None:
            start = procs[launcher][2]
            _send_hotkey("exit", launcher, start)
            threading.Thread(target=_end_by_force, args=(launcher, start, _game_processes(procs, launcher)),
                             name="quit-watch", daemon=True).start()
    except es_api.EsError:
        pass
    deadline = time.monotonic() + QUIT_WAIT
    while game_running():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
    return True


def _es_game_gone():
    try:
        return es_api.running_game() is None
    except es_api.EsError:
        return False                # not answering: /proc decides


def _came_up(timeout, over=_es_game_gone):
    """After ES has the game running: True once the launcher's program has run for ON_SCREEN_AFTER seconds, or the
    launcher still runs after `timeout` seconds (slow gameStart scripts); False when it ended first, or went on to
    its gameStop scripts. ES lists the game from just before it starts the launcher, so a launcher that is not there
    yet is waited for, until over() says the game is over (ES no longer lists one: it ended between two looks)."""
    deadline, seen = time.monotonic() + timeout, False
    while True:
        procs = _procs()
        launcher = _launcher(procs)
        if launcher is not None:
            seen = True
            if _on_screen(procs, launcher):
                return True
            if _stopping(procs, launcher):
                return False
        elif seen or over():
            return False
        if time.monotonic() >= deadline:
            return seen
        time.sleep(0.25)


def _down(e):
    if e.sent:
        return "EmulationStation does not answer, so the game was not started."
    return "EmulationStation is not running, so it cannot start the game."


async def launch_game(path):
    """Have EmulationStation start the game at `path` (the path ES lists it under). Returns None once the game runs,
    else the reason it did not start. ES does the launch itself (its controller settings go along): a game that
    runs is closed first, then POST /launch (es_api.launch checks first that ES would start it), then this waits
    until ES has it running and its emulator has been up for a second (an emulator that fails at once shows in
    /runningGame for a moment too). When ES asks something first (a missing BIOS: CheckBiosesAtLaunch is on by
    default; a file type the core does not take), its question stays on the arcade's screen with YES focused, the
    launch waits for the answer, and this returns after START_WAIT seconds with a text that says so.
    A game ES lists straight under a group system (a script in Ports' own folder; snes's own ROMs once sufami has
    games) is one its /launch cannot find (es_api.InGroup): bat_outside starts it the way ES would, with ES away
    meanwhile. After such a game, the next launch waits until ES is back."""
    loop = asyncio.get_running_loop()

    def blocking(fn, *args):
        return loop.run_in_executor(None, fn, *args)

    outside = _outside()
    if await blocking(game_running) and not await blocking(_quit_running):
        return "The running game did not close, so this one was not started."
    # a game started with ES away has just closed: ES comes back first (it loads its game lists anew)
    if not await blocking(outside.wait_idle, OUTSIDE_WAIT):
        return "EmulationStation is not back from the last game yet, so this one was not started."
    # ES's UI thread is free for the launch only once it has cleared its running game (after the gameStop scripts)
    try:
        if not await blocking(es_api.wait_stopped, QUIT_WAIT):
            return "EmulationStation still has a game running, so this one was not started."
    except es_api.EsDown as e:
        return _down(e)
    except es_api.EsError as e:
        return str(e)
    before = await blocking(_launch_log_time)
    try:
        await blocking(es_api.launch, path)
    except es_api.InGroup as e:
        # listed straight under a group: ES's /launch never looks there, so the game starts as ES would start it,
        # with ES away meanwhile (bat_outside)
        err = await blocking(outside.start, e.game, e.system)
        if err:
            return err
        return None if await blocking(_came_up, UP_WAIT, lambda: outside.phase() != "running") else CLOSED_AT_ONCE
    except es_api.EsDown as e:
        if not e.sent:
            return _down(e)
        log.warning("starting %s: EmulationStation took the request but did not answer", path)
    except (es_api.EsError, ValueError) as e:    # NotLaunchable, GameRunning, EsBusy: their text says why
        return str(e)
    # ES shows the game in /runningGame from just before the launcher starts until the launcher has exited
    started = None
    try:
        started = await blocking(es_api.wait_started, path, START_WAIT, 0.25)
    except es_api.EsError:
        pass                        # ES stopped answering: whether the game runs is told by /proc below
    if started is not None or await blocking(game_running):
        return None if await blocking(_came_up, UP_WAIT) else CLOSED_AT_ONCE
    if await blocking(_launch_log_time) > before:
        return CLOSED_AT_ONCE
    return ("The game did not start. EmulationStation may be asking something on the arcade's screen, such as "
            "whether to start it without a missing BIOS: answer there, or with the web pad (B is yes, A is no).")


# ---------------------------------------------------------------------------------------------- commands
_jobs = queue.Queue()
_worker = None
_worker_lock = threading.Lock()


def _submit(fn, *args):
    """Run fn(*args) on the commands thread: one after the other, in order, without holding up the caller."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="game-commands", daemon=True)
            _worker.start()
    _jobs.put((fn, args))


def _work():
    while True:
        fn, args = _jobs.get()
        try:
            fn(*args)
        except Exception:
            log.exception("game command")


def _hotkeygen(*args, timeout=10):
    return subprocess.run([shutil.which("hotkeygen") or "/usr/bin/hotkeygen", *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False)


def _hotkey_context():
    """(name, actions) of the hotkey daemon's current context; ("", set()) when it shows none, None when it cannot
    be read. Its name is "emulationstation" between games."""
    try:
        out = _hotkeygen("--list", timeout=5).stdout.decode("utf-8", "replace").splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out or not out[0].startswith("Context [") or "]" not in out[0]:
        return "", set()
    name, actions = out[0][len("Context ["):out[0].index("]")], set()
    for line in out[1:]:
        m = re.match(r"  (\S.*?)-+> ", line)       # "  save_state-----------> ['KEY_LEFTSHIFT', 'KEY_F3']"
        if not m:
            break
        actions.add(m.group(1))
    return name, actions


def _send_hotkey(action, launcher, start):
    if not _alive(launcher, start):
        return                      # the game ended meanwhile: in ES's menus "exit" would be Esc (back)
    ctx = _hotkey_context()
    if ctx is not None:
        name, actions = ctx
        if name in ("", "emulationstation"):
            log.info("game command %s not sent: the game's hotkeys are not active (yet)", action)
            return
        if action not in actions:
            log.info("game command %s: %s has no key for it", action, name)
            return
    try:
        r = _hotkeygen("--send", action)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("game command %s: the hotkey daemon did not take it: %s", action, e)
        return
    log.info("game command %s through the hotkey daemon%s", action, " failed" if r.returncode else "")


def _game_processes(procs, launcher):
    """{pid: start time} of what runs the game: everything below the launcher except its gameStop scripts (they
    run once the emulator has ended, and may take their time: syncing saves, say)."""
    skip = set()
    for p in _kids(procs, launcher):
        if _phase(p) == "gameStop":
            skip.add(p)
            skip.update(_descendants(procs, p))
    return {p: procs[p][2] for p in _descendants(procs, launcher) if p not in skip}


def _end_by_force(launcher, start, targets):
    """After QUIT: the game's processes as they were when QUIT came (`targets`, {pid: start time}) that are still
    there after QUIT_GRACE seconds are ended (SIGTERM, then SIGKILL), children before parents, as
    batocera-es-swissknife --emukill does. The launcher is left alone, and so is everything it started after QUIT:
    its gameStop scripts run once the emulator has ended, then it exits and ES comes back. Checked by pid and start
    time, so a game started after this one is never touched."""
    def left():
        procs = _procs()
        return procs, [p for p, st in targets.items() if procs.get(p, (None, None, None))[2] == st]

    deadline = time.monotonic() + QUIT_GRACE
    while time.monotonic() < deadline:
        if not _alive(launcher, start) or not left()[1]:
            return
        time.sleep(0.25)
    procs, alive = left()
    if any(comm == "wineserver" for comm, _, _ in procs.values()):
        return                      # Windows games take longer to close, and Batocera's own tool waits for them too
    log.warning("the game did not close %g s after QUIT: ending it", QUIT_GRACE)
    for sig, wait in ((signal.SIGTERM, TERM_GRACE), (signal.SIGKILL, 0)):
        procs, alive = left()
        if not alive:
            return
        victims = set(alive)
        for p in alive:
            victims.update(_descendants(procs, p))
        below = [p for p in reversed(_descendants(procs, launcher)) if p in victims]    # deepest first
        for pid in below + sorted(victims.difference(below)):     # then any that left the launcher's tree
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        end = time.monotonic() + wait
        while time.monotonic() < end and left()[1]:
            time.sleep(0.25)


def _ra_listening(procs, launcher):
    """True when the game is RetroArch and it listens for network commands (so control.py's command reached it)."""
    if not any(procs[p][0] == "retroarch" for p in _descendants(procs, launcher)):
        return False
    tail = b":%04X 00000000:0000 " % RA_CMD_PORT        # bound to the port, no peer
    for table in ("/proc/net/udp", "/proc/net/udp6"):
        try:
            with open(table, "rb") as f:
                data = f.read()
        except OSError:
            continue
        if tail in data or (b":%04X 00000000000000000000000000000000:0000 " % RA_CMD_PORT) in data:
            return True
    return False


def game_command(name):
    """After control.py sent RetroArch's network command `name`: the same through the hotkey daemon when the game
    does not take network commands (a standalone emulator, or RetroArch with them off). QUIT also starts the watch
    that ends a game that does not close. True when the hotkey daemon was asked. Returns at once."""
    action = HOTKEYS.get(name)
    if action is None:
        return False
    procs = _procs()
    launcher = _launcher(procs)
    if launcher is None:
        return False                # no game: never send "exit" to ES's menus
    start = procs[launcher][2]
    sent = not _ra_listening(procs, launcher)
    if sent:
        _submit(_send_hotkey, action, launcher, start)
    if name == "QUIT":
        threading.Thread(target=_end_by_force, args=(launcher, start, _game_processes(procs, launcher)),
                         name="quit-watch", daemon=True).start()
    return sent


# ---------------------------------------------------------------------------------------------- EmulationStation
def _kill_es(pid, start, why):
    if not _alive(pid, start):
        return
    log.warning("EmulationStation (pid %d) %s: killing it, its loop starts it again", pid, why)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _watch_es_quit(pid, start):
    """ES took /quit: if it has not ended after ES_QUIT_WAIT seconds, it hangs while quitting."""
    deadline = time.monotonic() + ES_QUIT_WAIT
    while time.monotonic() < deadline:
        if not _alive(pid, start):
            return
        time.sleep(0.5)
    _kill_es(pid, start, "did not quit %g s after /quit" % ES_QUIT_WAIT)


def restart_es(pid):
    """Restart EmulationStation: GET /quit, and the emulationstation-standalone loop starts it again (it reads its
    controller configs anew). Without the loop, Batocera's init script starts the whole display again. ES that does
    not answer, or does not end after /quit, is killed, as `batocera-es-swissknife --restart` does; its loop starts
    it again. Returns at once (error text or None): the busy step on the pages shows the rest. Refused during a
    game: ES would quit only once it ends, and killing ES or the display would leave the game running without it."""
    if game_running():
        return "A game is running: quit it first."
    if _outside().active():
        return "EmulationStation is coming back from the last game; try again in a moment."
    if not _es_loop_running():
        log.warning("EmulationStation's loop is not running: restarting the display through %s", ES_INIT)
        try:
            subprocess.Popen([ES_INIT, "restart"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        except OSError as e:
            return "EmulationStation could not be started again: %s" % e
        return None
    start = _procs().get(pid, (None, None, None))[2]
    if start is None:
        return None                 # it ended meanwhile, and its loop starts it again
    deadline = time.monotonic() + ES_ANSWER_WAIT
    while True:
        try:
            es_api.quit_es()
            break
        except es_api.GameRunning:
            return "A game is running: quit it first."
        except es_api.EsDown:
            pass                    # not answering yet: still loading its game lists, or hung
        except es_api.EsError as e:
            return str(e)
        if not _alive(pid, start):
            return None             # it restarted by itself meanwhile
        if time.monotonic() >= deadline:
            _kill_es(pid, start, "does not answer on %s:%d" % (es_api.HOST, es_api.PORT))
            return None
        time.sleep(1)
    threading.Thread(target=_watch_es_quit, args=(pid, start), name="es-quit-watch", daemon=True).start()
    return None


def is_retroarch(emulator, core):
    """The gameStart script gets Batocera's emulator name: "libretro" for RetroArch, the core comes separately."""
    return emulator == "libretro" or (emulator or "").startswith("libretro/")
