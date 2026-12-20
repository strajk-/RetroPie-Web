"""Batocera: starting a game that EmulationStation lists straight under a group system, the way ES itself starts it.

Which games: ES's web API (/launch) never looks in a group system (es_api.check_launch raises InGroup), and a system
becomes a group as soon as another system of its group has games. So the scripts in Ports' own folder (Ports is
always a group on Batocera: prboom, mrboom, sdlpop, ... are its children), snes's own ROMs once sufami, satellaview,
sgb or snes-msu1 have games, nes's once fds has, megadrive's once sega32x, pico or megadrive-msu have, and so on.
ES starts those only from its own menus.

How: the way Batocera itself runs Kodi (batocera-es-swissknife --kodi): ES is suspended
(/etc/init.d/S31emulationstation suspend: ES saves its game lists and quits, and its emulationstation-standalone loop
waits on /tmp/es-resume.fifo), the game runs with the command ES would run, then ES is resumed (its loop starts it
again and it reads its game lists anew, play counts included). Leaving ES running beside the game was tried on the
test VM and is worse: ES then still reacts to the controllers behind the game (it moved through its systems while the
game was played), keeps drawing and keeps its sound stream open, and its /runningGame says no game runs. While ES is
away, nothing but the game reacts to the controllers, as when ES starts a game itself. ES's API does not answer
meanwhile; the panel tells a running game from /proc (bat_games), which sees no difference.

What ES does for a game it starts (FileData::launchGame and getlaunchCommand in batocera-emulationstation 04b2a9e),
done here:
- the system's <command> from es_systems (a user es_systems_custom.cfg or es_systems.cfg replaces the shipped file,
  and es_systems_*.cfg files win for the systems they name), with %CONTROLLERSCONFIG% (the players ES would pass,
  bat_input.es_players), %SYSTEM%, %ROM%, %GAMEINFOXML% (/tmp/game.xml: the game's entry from its game list with
  absolute paths, or empty when it has none), %SYSTEMNAME% and the rest, plus -monitor when es_settings.cfg sets
  MonitorID; /tmp/es_input_players.cfg, which batocera-launch reads first;
- run through /bin/sh as ES runs it, its output into es_launch_stdout.log and es_launch_stderr.log, in ES's own
  environment (read from its process before it quits), under a D-Bus session of its own (ES's ends with ES);
- the game-start and game-end event scripts, if there are any (none on a stock Batocera);
- afterwards, when the game exited with 0: one more play, the time it was last played and the play time, written
  where ES writes them after a game: a recovery file (configs/emulationstation/recovery/<system>/<name>.xml) that ES
  merges into its game list when it loads, and saves into gamelist.xml the next time it quits.
Not done: the save state slot ES picks when the system keeps several (the game starts on the launcher's default),
the light gun, wheel, trackball and spinner flags of a game, netplay.

A runner process does it all (`bat_outside.py run JOBFILE`), in a session of its own, so that restarting the panel
does not stop it, and it resumes ES whatever happens. Its state is in STATE, in RAM (a reboot forgets it, and ES
starts anew then anyway). Should the runner die while ES waits, watchdog() resumes ES (bat_games.game_running calls
it, and control.py asks that every second or so).

Runs on Batocera's own Python. Standard library, plus es_api, bat_games (processes) and, in the panel only, bat_input
(the players)."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

import bat_games
import es_api

STATE = "/var/run/retropie-web-outside.json"       # the runner's state (RAM)
JOB_DIR = "/var/run/retropie-web-outside"          # the job the panel hands the runner, and its first answer
SUSPEND_FLAG = "/tmp/suspend.please"               # S31emulationstation suspend: the loop waits instead of restarting
RESUME_FIFO = "/tmp/es-resume.fifo"                # ... until a line comes through this
ES_HOME = "/userdata/system"
ES_CONFIG = ES_HOME + "/configs/emulationstation"
ES_SETTINGS = ES_CONFIG + "/es_settings.cfg"
RECOVERY = ES_CONFIG + "/recovery"
ES_SYSTEMS_SHIPPED = "/usr/share/emulationstation"
LOGS = ES_HOME + "/logs"
GAME_XML = "/tmp/game.xml"
PLAYERS_XML = "/tmp/es_input_players.cfg"
EVENT_DIRS = (ES_CONFIG + "/scripts", "/usr/share/emulationstation/scripts", "/var/run/emulationstation/scripts")
EVENT_EXTS = (".exe", ".cmd", ".bat", ".ps1", ".sh", ".py")    # of the single scripts that get the event's name

QUIT_WAIT = 60.0          # seconds ES gets to save its game lists and quit (thousands of games on a Pi take a while)
LOOP_WAIT = 5.0           # then until its loop has taken the suspend flag and waits for the resume
START_WAIT = QUIT_WAIT + LOOP_WAIT + 10.0          # start(): until the runner has the game's command running
RESUME_WAIT = 180.0       # seconds the runner waits for ES to answer again (it loads every game list at its start)
FIFO_WAIT = 10.0          # seconds the runner tries to reach the loop's resume read
SAFE = re.compile(r"[A-Za-z0-9_./+,:=@%-]")


# ---------------------------------------------------------------------------------------------- the state file
def _read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write_state(d):
    tmp = STATE + ".%d.part" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, STATE)


def _start_time(pid):
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            data = f.read()
        return int(data[data.rfind(b")") + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _runner_alive(d):
    try:
        pid, start = int(d["pid"]), int(d["start"])
    except (KeyError, TypeError, ValueError):
        return False
    return bat_games._alive(pid, start)


def phase():
    """What the runner does now: "suspending", "running", "resuming", or None when no runner works. "failed" when it
    could not start the game (its text in state()["error"]) and is putting ES back."""
    d = _read_state()
    return d.get("phase") if d and _runner_alive(d) else None


def state():
    return _read_state() or {}


def active():
    """True while a runner works: ES is away, or coming back."""
    return phase() is not None


_watchdog_lock = threading.Lock()


def _new_runner():
    """For a resume the watchdog sends: True once a new runner has written its state (it may be pausing ES again,
    and that pause is its own to end)."""
    return os.path.exists(STATE)


def watchdog():
    """A runner that died (killed) leaves ES waiting for a resume that never comes: resume it, once its game has
    ended too (ES back during the game would react to the controllers). Cheap when there is nothing to do (one
    stat), and it never waits: it may be called on control.py's event loop. Several threads call it (control.py's
    watch every second, a launch, a quit): one at a time looks, the others return, and only the one whose removal
    of the state worked resumes ES, so ES gets one resume."""
    if not os.path.exists(STATE):
        return
    if not _watchdog_lock.acquire(blocking=False):
        return                        # another thread is looking right now
    try:
        d = _read_state()
        if d and _runner_alive(d):
            return
        if d and d.get("suspended") and bat_games._launcher(bat_games._procs()) is not None:
            return
        try:
            os.remove(STATE)
        except OSError:
            return                    # removed meanwhile (the runner at its end, or a new start): not ours to resume
    finally:
        _watchdog_lock.release()
    if d and d.get("suspended"):
        bat_games.log.warning("the runner of %s is gone: resuming EmulationStation", d.get("path"))
        threading.Thread(target=_resume, args=(FIFO_WAIT, _new_runner), name="outside-resume", daemon=True).start()


def wait_idle(timeout):
    """After a game this module started: True once its runner is done (ES is back and answers), False if it is still
    at work after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while active():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
    return True


# ---------------------------------------------------------------------------------------------- what ES would run
def _xml(path):
    try:
        return ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None


def _systems_files():
    """ES's system files in the order they apply: the base (a user es_systems_custom.cfg or es_systems.cfg replaces
    the shipped one), then every es_systems_*.cfg, the shipped ones first, each winning for the systems it names."""
    base = next((p for p in (ES_CONFIG + "/es_systems_custom.cfg", ES_CONFIG + "/es_systems.cfg") if os.path.isfile(p)),
                ES_SYSTEMS_SHIPPED + "/es_systems.cfg")
    files = [base]
    for folder in (ES_SYSTEMS_SHIPPED, ES_CONFIG):
        try:
            files += sorted(os.path.join(folder, f) for f in os.listdir(folder)
                            if re.match(r"es_systems_.+\.cfg$", f) and f != "es_systems_custom.cfg")
        except OSError:
            pass
    return files


def system_info(sid):
    """{"command", "path", "fullname", "emulators"} of a system as ES has it from its files (later files win tag by
    tag), or None when no file names it."""
    out = None
    for path in _systems_files():
        root = _xml(path)
        for s in root.findall("system") if root is not None else ():
            if (s.findtext("name") or "").strip() != sid:
                continue
            out = out or {"command": "", "path": "", "fullname": sid, "emulators": []}
            for tag, key in (("command", "command"), ("path", "path"), ("fullname", "fullname")):
                text = s.findtext(tag)
                if text and text.strip():
                    out[key] = text.strip()
            emus = [e.get("name") for e in s.iter("emulator") if e.get("name")]
            if emus:
                out["emulators"] = emus
    return out


def _esc(text):
    """A path or word for /bin/sh, the way ES's getEscapedPath writes it (a backslash before what the shell would
    take apart), stricter: every ASCII character that is not plainly safe gets one. Other characters pass as they
    are (sh leaves them alone)."""
    return "".join(c if SAFE.match(c) or ord(c) > 127 else "\\" + c for c in text)


def _quoted(text):
    """ES's formatCommandLineArgument (double quotes around a name with spaces), with $, ` and \\ kept literal."""
    inner = re.sub(r'(["$`\\])', r"\\\1", text)
    return '"%s"' % inner if " " in text else inner


def _conf_value(key):
    try:
        with open(ES_HOME + "/batocera.conf", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith(key + "="):
                    return line[len(key) + 1:].strip()
    except OSError:
        pass
    return ""


def _monitor():
    root = _xml(ES_SETTINGS)
    for s in root if root is not None else ():
        if s.get("name") == "MonitorID":
            try:
                return int(s.get("value"))
            except (TypeError, ValueError):
                return -1
    return -1


def controllers_arg(players):
    """%CONTROLLERSCONFIG% as ES builds it (InputManager::configureEmulators, with Batocera's -pNdevicepath): each
    player's arguments and a space, the name in double quotes."""
    out = ""
    for p in players:
        n = p["player"]
        out += ('-p%(n)dindex %(index)d -p%(n)dguid %(guid)s -p%(n)dname "%(name)s" -p%(n)dnbbuttons %(nbbuttons)d '
                '-p%(n)dnbhats %(nbhats)d -p%(n)dnbaxes %(nbaxes)d -p%(n)ddevicepath %(devicepath)s '
                % dict(p, n=n, guid=_esc(p["guid"]), name=re.sub(r'(["$`\\])', r"\\\1", p["name"]),
                       devicepath=_esc(p["devicepath"])))
    return out


def build_command(template, sid, path, name, fullname, players, emulators):
    """The command line ES would run for the game (getlaunchCommand), %GAMEINFOXML% left in: the runner fills it in
    once the game list is saved. Values the shell must not take apart are escaped."""
    stem = os.path.splitext(os.path.basename(path))[0]
    rel = os.path.basename(path)
    emulator = (_conf_value('%s["%s"].emulator' % (sid, rel)) or _conf_value(sid + ".emulator")
                or (emulators[0] if emulators else ""))
    core = _conf_value('%s["%s"].core' % (sid, rel)) or _conf_value(sid + ".core")
    cmd = template
    for key, value in (("%CONTROLLERSCONFIG%", controllers_arg(players)), ("%SYSTEM%", _esc(sid)),
                       ("%ROM%", _esc(path)), ("%BASENAME%", _esc(stem)), ("%ROM_RAW%", _esc(path)),
                       ("%EMULATOR%", _esc(emulator)), ("%CORE%", _esc(core)), ("%HOME%", ES_HOME),
                       ("%GAMENAME%", _quoted(name)), ("%SYSTEMNAME%", _quoted(fullname)), ("%NETPLAY%", "")):
        cmd = cmd.replace(key, value)
    monitor = _monitor()
    if monitor >= 0 and " -system " in cmd:
        cmd += " -monitor %d" % monitor
    return cmd


def _es_environ(pid):
    """ES's environment (the game gets the same: DISPLAY, XAUTHORITY or WAYLAND_DISPLAY, HOME, XDG_RUNTIME_DIR, ...),
    without its D-Bus session, which ends with ES."""
    try:
        with open("/proc/%d/environ" % pid, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    env = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep and k and k not in (b"DBUS_SESSION_BUS_ADDRESS", b"_"):
            env[k.decode("utf-8", "surrogateescape")] = v.decode("utf-8", "surrogateescape")
    return env


# ---------------------------------------------------------------------------------------------- the panel's side
def start(game, system):
    """Start the game (es_api.InGroup's game and group) with ES away, from the panel (blocks; not on the event loop).
    None once the game's command runs (bat_games then waits for it on screen), else the reason it did not start."""
    import bat_input                      # the panel only: the runner needs none of it
    if active():
        return "The last game is still closing; try again in a moment."
    path = game.get("path") or ""
    sid = game.get("systemName") or system.get("name")
    info = system_info(sid)
    if not info or not info["command"]:
        return "EmulationStation's system files have no command for %s, so the game was not started." % sid
    pid = bat_games.es_pid()
    env = _es_environ(pid) if pid else None
    if not env:
        return "EmulationStation is not running, so it cannot start the game."
    if not bat_games._es_loop_running():
        return ("EmulationStation was not started by Batocera's own loop, so it would not come back after the game; "
                "the game was not started.")
    players = bat_input.es_players()
    name = str(game.get("name") or "").strip() or os.path.splitext(os.path.basename(path))[0]
    job = {"path": path, "system": sid, "name": name, "root": info["path"] or os.path.join(es_api.ROMS, sid),
           "command": build_command(info["command"], sid, path, name, system.get("fullname") or info["fullname"],
                                    players, info["emulators"]),
           "players_xml": bat_input.es_players_xml(players), "env": env}
    os.makedirs(JOB_DIR, mode=0o700, exist_ok=True)
    jobfile, answer = os.path.join(JOB_DIR, "job.json"), os.path.join(JOB_DIR, "answer.json")
    for f in (STATE, answer):
        try:
            os.remove(f)
        except OSError:
            pass
    with open(jobfile + ".part", "w", encoding="utf-8") as f:
        json.dump(job, f)
    os.replace(jobfile + ".part", jobfile)
    logfile = os.path.join(LOGS, "retropie-web-outside.log")
    try:
        big = os.path.getsize(logfile) > 256 * 1024
    except OSError:
        big = False
    try:
        with open(logfile, "wb" if big else "ab") as log:
            proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run", jobfile],
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                    close_fds=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    except OSError as e:
        return "The game could not be started: %s" % e
    bat_games.log.info("starting %s with EmulationStation away (%s is a group in EmulationStation)", path,
                       system.get("name"))
    try:
        deadline = time.monotonic() + START_WAIT
        while time.monotonic() < deadline:
            ended = proc.poll() is not None
            said = _answer(answer)
            if said is not None:
                return said.get("error") or None
            if ended:
                return "The game could not be started (%s says why)." % logfile
            time.sleep(0.2)
        return "EmulationStation did not step aside in time, so the game was not started."
    finally:
        if proc.poll() is None:       # it goes on with the game: reap it when it ends (no zombie left behind)
            threading.Thread(target=proc.wait, name="outside-runner", daemon=True).start()


def _answer(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------- the runner
def _say(text):
    sys.stdout.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    sys.stdout.flush()


def _suspend(st):
    """S31emulationstation suspend, waited for: ES saves its lists and quits, its loop takes the flag and waits on
    the FIFO. True once that is so; else st["error"] says why (and ES is still or again running)."""
    pid = bat_games.es_pid()
    start = bat_games._procs().get(pid, (None, None, None))[2] if pid else None
    if start is None:
        st["error"] = "EmulationStation is not running, so it cannot start the game."
        return False
    try:
        fifo = stat.S_ISFIFO(os.stat(RESUME_FIFO).st_mode)
    except OSError:
        fifo = False
    if not fifo:
        try:                          # as S31emulationstation suspend: without it the loop starts ES again at once
            os.remove(RESUME_FIFO)
        except OSError:
            pass
        os.mkfifo(RESUME_FIFO, 0o666)
    # from here on ES must be resumed, whatever happens: said in the state before the flag exists, so that a runner
    # that dies after making it leaves the watchdog a state that has it removed (left behind, the flag would make
    # the loop wait for good the next time ES quits for any reason)
    st["suspended"] = True
    _write_state(st)
    with open(SUSPEND_FLAG, "w"):
        pass
    try:
        es_api.quit_es()
    except es_api.EsError as e:
        try:
            os.remove(SUSPEND_FLAG)
        except OSError:
            pass
        st["suspended"] = False
        _write_state(st)
        st["error"] = "EmulationStation did not step aside, so the game was not started: %s" % e
        return False
    deadline = time.monotonic() + QUIT_WAIT
    while bat_games._alive(pid, start):
        if time.monotonic() >= deadline:
            st["error"] = "EmulationStation did not close within %d seconds, so the game was not started." % QUIT_WAIT
            return False
        time.sleep(0.1)
    deadline = time.monotonic() + LOOP_WAIT
    while os.path.exists(SUSPEND_FLAG):          # the loop removes it when it starts waiting
        if time.monotonic() >= deadline:
            st["error"] = "EmulationStation's loop did not take the pause, so the game was not started."
            return False
        time.sleep(0.1)
    if bat_games.es_pid() is not None:
        st["suspended"] = False
        st["error"] = "EmulationStation started again at once, so the game was not started."
        return False
    return True


def _resume(wait, superseded=None):
    """S31emulationstation resume, without hanging: the line goes into the FIFO only while the loop reads it. A
    resume the watchdog sends gives up once superseded() is true (a new runner started: ES waiting then is waiting
    for that one), so a resume still trying cannot end a later game's pause."""
    if superseded is not None and superseded():
        return False
    try:
        os.remove(SUSPEND_FLAG)
    except OSError:
        pass
    deadline = time.monotonic() + wait
    while True:
        if superseded is not None and superseded():
            return False
        try:
            fd = os.open(RESUME_FIFO, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:               # ENXIO: nobody reads (yet); ENOENT: no FIFO
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)
            continue
        try:
            os.write(fd, b"resume\n")
        finally:
            os.close(fd)
        return True


def _fire(event, *args):
    """ES's Scripting::fireEvent for game-start and game-end: every file in scripts/<event>/ of ES's three script
    folders with the event's arguments, and every script right in those folders with the event's name first. Not
    waited for, their output into es_script_stdout.log / es_script_stderr.log, as ES does."""
    runs = []
    for folder in EVENT_DIRS:
        sub = os.path.join(folder, event)
        try:
            runs += [[os.path.join(sub, f)] + list(args) for f in sorted(os.listdir(sub))
                     if os.path.isfile(os.path.join(sub, f))]
        except OSError:
            pass
        try:
            runs += [[os.path.join(folder, f), event] + list(args) for f in sorted(os.listdir(folder))
                     if os.path.isfile(os.path.join(folder, f)) and os.path.splitext(f)[1].lower() in EVENT_EXTS]
        except OSError:
            pass
    for argv in runs:
        try:
            with open(os.path.join(LOGS, "es_script_stdout.log"), "ab") as out, \
                    open(os.path.join(LOGS, "es_script_stderr.log"), "ab") as err:
                subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True,
                                 close_fds=True)
        except OSError as e:
            _say("event script %s: %s" % (argv[0], e))


def _gamelist(root, sid):
    """The game list ES reads for the system (SystemData::getGamelistPath)."""
    own = os.path.join(root, "gamelist.xml")
    if os.path.exists(own):
        return own
    other = os.path.join(ES_CONFIG, "gamelists", sid, "gamelist.xml")
    return other if os.path.exists(other) else own


def _resolve(text, root):
    """A path as ES writes it in a game list ("./x", "~/x", absolute) -> absolute."""
    text = (text or "").strip()
    if text.startswith("./"):
        return os.path.normpath(os.path.join(root, text[2:]))
    if text.startswith("~/"):
        return os.path.normpath(os.path.join(ES_HOME, text[2:]))
    return os.path.normpath(text) if text.startswith("/") else os.path.normpath(os.path.join(root, text))


def _entry(gamelist, root, path):
    """(the game's <game> element from the game list, or None; the list's size, ES's "parentHash")."""
    try:
        size = os.path.getsize(gamelist)
    except OSError:
        return None, 0
    doc = _xml(gamelist)
    want = os.path.normpath(path)
    for g in doc.findall("game") if doc is not None else ():
        if _resolve(g.findtext("path"), root) == want:
            return g, size
    return None, size


def _write_xml(path, root_el):
    ET.indent(root_el, "\t")
    data = b'<?xml version="1.0"?>\n' + ET.tostring(root_el, encoding="unicode").encode("utf-8") + b"\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _game_xml(job):
    """/tmp/game.xml as ES writes it (saveToXml with full paths), from the game's entry in its game list; "" for
    %GAMEINFOXML% (and no file) when the game has no entry, as ES does."""
    root = job["root"]
    node, size = _entry(_gamelist(root, job["system"]), root, job["path"])
    if node is None:
        try:
            os.remove(GAME_XML)
        except OSError:
            pass
        return ""
    node = ET.fromstring(ET.tostring(node))
    for child in node:
        if child.text and child.text.strip().startswith(("./", "~/")):
            child.text = _resolve(child.text, root)
    top = ET.Element("gameList", {"parentHash": str(size)})
    top.append(node)
    _write_xml(GAME_XML, top)
    return GAME_XML


def _set(node, tag, text):
    el = node.find(tag)
    if el is None:
        el = ET.SubElement(node, tag)
    el.text = text


def _count_play(job, seconds):
    """What ES does after a game that exited with 0: one more play, the time it was last played, the play time (when
    it ran 10 seconds or more), kept as a recovery file of the system (saveToGamelistRecovery) that ES merges into the
    game list when it loads. The rest of the entry is the game list's, so nothing else changes."""
    root, sid, path = job["root"], job["system"], job["path"]
    gamelist = _gamelist(root, sid)
    node, size = _entry(gamelist, root, path)
    rel = os.path.relpath(path, root)
    if node is None:
        node = ET.Element("game")
        ET.SubElement(node, "path").text = "./" + rel
        ET.SubElement(node, "name").text = job["name"]
    else:
        node = ET.fromstring(ET.tostring(node))
        node.find("path").text = "./" + rel
    try:
        plays = int(node.findtext("playcount") or 0)
    except ValueError:
        plays = 0
    _set(node, "playcount", str(plays + 1))
    _set(node, "lastplayed", time.strftime("%Y%m%dT%H%M%S"))
    if seconds >= 10:
        try:
            before = int(node.findtext("gametime") or 0)
        except ValueError:
            before = 0
        _set(node, "gametime", str(before + int(seconds)))
    top = ET.Element("gameList", {"parentHash": str(size)})
    top.append(node)
    out = os.path.join(RECOVERY, sid, os.path.dirname(rel), os.path.splitext(os.path.basename(rel))[0] + ".xml")
    _write_xml(os.path.normpath(out), top)
    _say("play counted: %s (%s, played %d s)" % (out, node.findtext("playcount"), seconds))


def _run_game(job):
    """The command, as ES runs it (ProcessStartInfo::run: through /bin/sh, its exit code kept, stderr and the first
    300 lines of stdout into ES's launch logs). The exit code."""
    xml_path = _game_xml(job)
    cmd = job["command"].replace("%GAMEINFOXML%", _esc(xml_path) if xml_path else "")
    with open(PLAYERS_XML + ".part", "w", encoding="utf-8") as f:
        f.write(job["players_xml"])
    os.replace(PLAYERS_XML + ".part", PLAYERS_XML)
    wrapped = ("((((%s 2> %s ; echo $? >&3) | head -300 > %s) 3>&1) | (read xs; exit $xs))"
               % (cmd, os.path.join(LOGS, "es_launch_stderr.log"), os.path.join(LOGS, "es_launch_stdout.log")))
    argv = ["/bin/sh", "-c", wrapped]
    dbus = shutil.which("dbus-run-session")
    if dbus:
        argv = [dbus, "--"] + argv
    _say("running: %s" % cmd)
    try:
        return subprocess.run(argv, env=job["env"], cwd="/userdata", stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode
    except OSError as e:
        _say("could not run the game: %s" % e)
        return 1


def _tell(jobfile, error):
    """The runner's one answer to start(): None (the game's command runs) or the reason it does not."""
    path = os.path.join(os.path.dirname(jobfile), "answer.json")
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump({"error": error}, f)
    os.replace(path + ".part", path)


def run(jobfile):
    with open(jobfile, encoding="utf-8") as f:
        job = json.load(f)
    st = {"pid": os.getpid(), "start": _start_time(os.getpid()), "phase": "suspending", "path": job["path"],
          "system": job["system"], "suspended": False}
    _write_state(st)
    _say("starting %s (%s)" % (job["path"], job["system"]))
    told = False
    try:
        if _suspend(st):
            _say("EmulationStation is away")
            st["phase"] = "running"
            _write_state(st)
            _tell(jobfile, None)
            told = True
            _fire("game-start", job["path"], os.path.splitext(os.path.basename(job["path"]))[0], job["name"])
            began = time.monotonic()
            rc = _run_game(job)
            seconds = time.monotonic() - began
            _say("the game ended with %d after %d s" % (rc, seconds))
            _fire("game-end")
            if rc == 0:
                try:
                    _count_play(job, seconds)
                except Exception as e:           # never keep ES away for this
                    _say("the play was not counted: %s" % e)
        else:
            _say("not started: %s" % st.get("error"))
            st["phase"] = "failed"
            _write_state(st)
    except Exception as e:
        _say("failed: %r" % e)
        st.setdefault("error", "The game could not be started: %s" % e)
    finally:
        if not told:
            try:
                _tell(jobfile, st.get("error") or "The game could not be started.")
            except OSError:
                pass
        if st.get("suspended"):
            st["phase"] = "resuming" if st["phase"] != "failed" else "failed"
            _write_state(st)
            if _resume(FIFO_WAIT):
                _say("EmulationStation resumed")
            else:
                _say("EmulationStation's loop did not take the resume; is it still running?")
            deadline = time.monotonic() + RESUME_WAIT
            while not es_api.alive() and time.monotonic() < deadline:
                time.sleep(0.5)
            _say("EmulationStation answers" if es_api.alive() else "EmulationStation does not answer yet")
        for f in (STATE, jobfile):
            try:
                os.remove(f)
            except OSError:
                pass


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        run(sys.argv[2])
    else:
        sys.exit("usage: bat_outside.py run JOBFILE")
