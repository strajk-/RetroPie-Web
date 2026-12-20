"""Batocera: the game library of arcade_platform.INTERFACE, with the same functions, shapes and command line as
library.py (which sits next to this file once installed), filled from EmulationStation's HTTP API (es_api) instead of
es_systems.cfg and gamelist.xml. The API is ES's live state: only the systems it loaded (those with games, after the
es_systems_*.cfg merges and the user's hidden systems), groups folded as ES shows them, the games /launch can find,
and metadata that gamelist.xml gets only when ES exits. Read only: nothing here writes to ES or to the ROM folders.

Systems: GET /systems, keeping what ES's own carousel shows: no collections, no hidden systems, none without games.
A group (Ports; and snes, nes, megadrive, ... once a sibling system such as sufami has games) shows once, with its
children's games; the children themselves are left out (ES lists them with visible false).
Games: GET /systems/{sys}/games, without hidden games and without the panel's own "Web Panel" entry in Ports (on
RetroPie that entry sits in the "retropie" menu, which the Games page leaves out too). A group's own games are left
out as well (the scripts in Ports' own folder; snes's own ROMs once sufami has games): ES lists them under the group,
and its /launch never looks in a group, so the panel could not start them (es_api.check_launch). Only its children's
games are offered; a group with none of those is not shown at all. `id` is ES's id (the MD5 of the path, URL-safe),
`path` the absolute path /launch takes, `system` the system ES files the game under (a group's child). `image` is a
box art file once known; until then the API route ES names for it (a game with art), else None.
Box art: GET /systems/{sys}/games/{id}?localpaths=true gives the files; "thumbnail" (where Batocera's scraper puts the
box) before "image" (a screenshot), the first that exists under /userdata/roms or ES's config folder.

Caching, so that the pages (each polls /api/library every 10 s) cost ES little and the Games page opens at once:
- The system list is kept SYSTEMS_TTL seconds in memory and renewed in a thread. control.py calls systems() and
  system() on its event loop, which carries the controllers' input, so they never wait for ES while a list is known
  (in memory, or DISK/es-systems.json from before): the caller gets that one and the thread brings the next. Only
  with nothing known at all (the first call after an install) does a caller wait, at most FIRST_WAIT. The file also
  serves while ES is down (restarting, or not up yet after a boot).
- A system's game list is kept in memory and in DISK/<system>.json. It stays right while ES's counts for the system
  (and its group's children) stay the same; otherwise it is read again before it is served. Scrapes and edits change
  no counts: a list older than LIST_TTL, or from before ES restarted, is served and renewed in the background, by a
  helper process (the panel's own process never parses ES's lists: its event loop carries the controllers' input).
  Not while a game runs: ES's lists cannot change then, and reading them would take CPU from the game.
- A list file another process wrote is told by its inode and date, never by the clock: a Pi has no clock of its own
  and may boot with an earlier time than the one its lists were written with.
- While ES is down the last lists are served as they are; no game can start then anyway.
Thumbnails, their names and the box art shapes are library.py's.

  bat_library.py worker STATE_DIR                      jobs from the panel, one JSON line each: ["games", home, id]
                                                       or ["thumb", src, out, width]; answers 1 or 0
  bat_library.py warm HOME STATE_DIR WIDTH [SKIP...]  everything ahead of time: every list, every box art path,
                                                       every missing thumbnail; progress lines as library.py's
  bat_library.py refresh DISK SYSTEM...               (started from here) read those lists again"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import es_api
import library
from library import make_thumb, thumb_file                         # noqa: F401  (part of the interface)

ROMS = es_api.ROMS                       # /userdata/roms
ES_CONFIG = "/userdata/system/configs/emulationstation"
ART_KINDS = ("thumbnail", "image")       # box art first: Batocera's scraper puts the box in thumbnail
API_ROUTE = "/systems/"                  # how ES names media in its lists (no file path there)
# The panel's own entry in Ports (batocera/install.sh puts it there): the menu on the TV, no game.
PANEL_ENTRIES = {ROMS + "/ports/Web Panel.sh"}

DISK = None                    # the folder for game lists read before (control.py sets it); None: memory only
# Systems that are no games. ES leaves them out as long as they are empty, and should mark them as no game systems
# once they are not: Batocera's screenshot viewer, media library and recordings.
HIDDEN_SYSTEMS = {"imageviewer", "library", "recordings"}

SYSTEMS_TTL = 5.0              # seconds the system list is used before ES is asked again
FIRST_WAIT = 1.0               # how long a caller waits for the system list when none is known yet (ES: a few ms)
LIST_TTL = 300.0               # a game list older than this is renewed in the background
RENEW_GAP = 60.0               # at most one background renewal of a system in this time (ES busy: no retry storm)
READ_WAIT = 2.0                # how long a read in the panel waits for a reload of ES's game lists (es_api's guard)
ART_PAUSE = 5.0                # no art lookups for this long after one failed (ES hung, down or reloading)
WARM_ES_WAIT = 600.0           # warm: how long to wait for ES to answer (it comes up after the panel at boot)
FORMAT = 2                     # of the files in DISK (2: a group's own games left out; lists of 1 are read again)

_lock = threading.Lock()
_snap = None                   # the system list: see _make_snapshot
_snap_renewing = None          # threading.Event of the renewal in flight
_sync = False                  # renew in the caller's thread (the helper processes: nothing else to do meanwhile)
_saved = {}                    # what this process last wrote to es-systems.json
_lists = {}                    # system id -> {"key", "instance", "at", "games", "file"}
_renew = {"pending": set(), "last": {}, "busy": False}
_shapes = {}
_es = {"pid": None}
_failed = {"lists": 0}         # lists ES could not give (warm then keeps every thumbnail)
_art_pause = {"until": 0.0}    # ES did not answer an art lookup: the next ones wait for this time, unasked


# ---- EmulationStation's process ------------------------------------------------------------------------------------

def _is_es(pid):
    # by the program, not the name: the emulationstation-standalone loop around it has the same 15-character comm
    try:
        return os.path.basename(os.readlink("/proc/%d/exe" % pid)) == "emulationstation"
    except OSError:
        return False


def _es_instance():
    """"pid:start time" of the running EmulationStation, or None. A new one has read the game lists from disk again
    (scrapes, gamelist.xml edits), which shows in no count."""
    pid = _es["pid"]
    if pid is None or not _is_es(pid):
        try:
            pid = next((int(p) for p in os.listdir("/proc") if p.isdigit() and _is_es(int(p))), None)
        except OSError:
            pid = None
        _es["pid"] = pid
    if pid is None:
        return None
    try:
        with open("/proc/%d/stat" % pid) as f:
            data = f.read()
        return "%d:%s" % (pid, data[data.rindex(")") + 2:].split()[19])      # field 22, the start time
    except (OSError, ValueError, IndexError):
        return None


# ---- systems -------------------------------------------------------------------------------------------------------

def _shown(e):
    return (e.get("name") and not e.get("collection") and e.get("visible")
            and (e.get("gamesystem") or e.get("groupsystem"))
            and (e.get("visibleGames") or 0) > 0 and e["name"] not in HIDDEN_SYSTEMS)


def _make_snapshot(entries, live, instance):
    """The system list as the functions here use it. `entries` are /systems as es_api gives them (children and
    collections too); `live` is False when they are what was known before ES stopped answering. `keys` holds, per
    system, ES's counts for it and its group's children: a game list is right while they stay the same."""
    shown = {}
    for e in entries:
        if _shown(e):
            sid = e["name"]
            shown[sid] = {"id": sid, "name": e.get("fullname") or sid, "path": ROMS + "/" + sid,
                          "extensions": list(e.get("extensions") or []), "command": "", "count": e["visibleGames"],
                          "group": bool(e.get("groupsystem"))}
    keys = {sid: sorted(([e["name"], e.get("totalGames"), e.get("visibleGames"), e.get("hiddenGames")]
                         for e in entries if e.get("name") == sid or e.get("group") == sid), key=lambda k: k[0])
            for sid in shown}
    return {"at": time.monotonic(), "entries": entries, "list": list(shown.values()), "shown": shown, "keys": keys,
            "live": live, "instance": instance}


_EMPTY = _make_snapshot([], False, None)


def _disk_snapshot():
    try:
        with open(os.path.join(DISK, "es-systems.json"), encoding="utf-8") as f:
            d = json.load(f)
        if d.get("format") == FORMAT:
            return _make_snapshot(d["systems"], False, None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _save_systems(entries):
    if not DISK or _saved.get("systems") == entries:
        return
    if _write(os.path.join(DISK, "es-systems.json"), {"format": FORMAT, "systems": entries}) is not None:
        _saved["systems"] = entries


def _renew_systems(ev):
    global _snap, _snap_renewing
    try:
        try:
            instance = _es_instance()
            entries = es_api.systems()
            old = _snap
            if not entries and old is not None and old["entries"] and not old.get("empty_once"):
                # ES lists nothing for a moment while it reloads its game lists: believe it the second time
                new = dict(old, at=time.monotonic(), empty_once=True)
            else:
                new = _make_snapshot(entries, True, instance)
                _save_systems(entries)
        except es_api.EsDown:
            old = _snap or _disk_snapshot()
            new = _make_snapshot(old["entries"] if old else [], False, None)
        except (es_api.EsError, OSError):         # busy (a reload), or an answer it did not expect: keep what is known
            new = dict(_snap or _disk_snapshot() or _EMPTY, at=time.monotonic())
        with _lock:
            _snap = new
    finally:
        if ev is not None:
            with _lock:
                if _snap_renewing is ev:
                    _snap_renewing = None
            ev.set()


def _snapshot():
    global _snap_renewing
    with _lock:
        snap, ev = _snap, _snap_renewing
        if snap is not None and time.monotonic() - snap["at"] < SYSTEMS_TTL:
            return snap
        if not _sync and ev is None:
            ev = _snap_renewing = threading.Event()
            threading.Thread(target=_renew_systems, args=(ev,), name="es-systems", daemon=True).start()
    if _sync:
        _renew_systems(None)
        return _snap
    if snap is None:
        snap = _disk_snapshot()
    if snap is None:                 # nothing to show meanwhile: worth a moment (the event loop, once per install)
        ev.wait(FIRST_WAIT)
    return _snap or snap or _EMPTY


def systems(home):
    """[{id, name, path, extensions, command, count, group}]: the systems ES shows, in its order. `count` is ES's own
    number of games (the Games page counts the list instead: Ports has the panel's entry too); `group` is True for
    a group that shows its children's games. `path` is the usual ROM folder (ES does not say) and `command` is empty:
    ES starts the games. `home` is not needed here."""
    return _snapshot()["list"]


def system(home, sid):
    return _snapshot()["shown"].get(sid)


# ---- game lists ----------------------------------------------------------------------------------------------------

def _disk_file(sid):
    return os.path.join(DISK, re.sub(r"[^A-Za-z0-9_.-]", "_", sid) + ".json")


def _stamp(st):
    # every write replaces the file, so a new inode tells a new version even within one tick of the file clock
    return (st.st_ino, st.st_mtime_ns)


def _write(path, data):
    """Write JSON at path in one step (others read it meanwhile); its _stamp, or None when it could not."""
    tmp = "%s.%d.%d.part" % (path, os.getpid(), threading.get_ident())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
            f.flush()
            stamp = _stamp(os.fstat(f.fileno()))
        os.replace(tmp, path)
        return stamp
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def _store(sid, entry):
    if DISK:
        f = _disk_file(sid)
        stamp = _write(f, {"format": FORMAT, "key": entry["key"], "instance": entry["instance"], "at": entry["at"],
                           "games": entry["games"]})
        if stamp is None:            # not written (disk full?): the file there is older than this list, keep off it
            try:
                stamp = _stamp(os.stat(f))
            except OSError:
                pass
        entry["file"] = stamp
    with _lock:
        _lists[sid] = entry


def _carry(old, new):
    """Box art files found before, for the same games, while ES still names art for them (no need to ask ES again).
    A file the new list already has stays: it was looked up later (warm asks again after scrapes)."""
    known = {g["id"]: g["image"] for g in old if g.get("image") and not g["image"].startswith(API_ROUTE)}
    for g in new:
        if g["image"] and g["image"].startswith(API_ROUTE) and g["id"] in known:
            g["image"] = known[g["id"]]


def _from_disk(sid, hit):
    """The list in DISK when another process wrote it since `hit` (the one in memory) was read or written; else
    None. Every writer has just read ES, so a file that changed is the newer list, whatever its clock said."""
    if not DISK:
        return None
    f = _disk_file(sid)
    try:
        stamp = _stamp(os.stat(f))
        if hit is not None and hit.get("file") == stamp:
            return None
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("format") != FORMAT:
            return None
        entry = {"key": d["key"], "instance": d.get("instance"), "at": float(d["at"]), "games": d["games"],
                 "file": stamp}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if hit is not None:
        _carry(hit["games"], entry["games"])         # art found in this process since
    with _lock:
        _lists[sid] = entry
    return entry


def _judge(hit, snap, sid):
    if hit is None:
        return "missing"
    if not snap["live"]:
        return "fresh"                                # ES down: the last list is all there is
    if hit["key"] != snap["keys"][sid]:
        return "changed"
    # both ways: a list from "the future" was read before the clock went back (a Pi sets its clock after booting)
    if hit["instance"] != snap["instance"] or abs(time.time() - hit["at"]) > LIST_TTL:
        return "stale"
    return "fresh"


def _normalise(sid, raw, group=False):
    """The games as the pages get them. For a group (`group` True) only its children's games: the group's own ones
    carry the group's name as their system, and ES's /launch skips groups."""
    out = []
    for g in raw:
        path = g.get("path") or ""
        if g.get("hidden") or not g.get("id") or path in PANEL_ENTRIES:
            continue
        if group and (g.get("systemName") or sid) == sid:
            continue
        date = str(g.get("releasedate") or "")         # "19930101T000000", or "not-a-date-time" when unknown
        name = str(g.get("name") or "").strip() or os.path.splitext(os.path.basename(path))[0]
        out.append({"id": g["id"], "name": name,
                    "image": next((g[k] for k in ART_KINDS if g.get(k)), None),
                    "year": date[:4] if re.match(r"\d{4}", date) else "",
                    "genre": str(g.get("genre") or "").strip(), "players": str(g.get("players") or "").strip(),
                    "path": path, "system": g.get("systemName") or sid})
    out.sort(key=lambda g: (g["name"].casefold(), g["id"]))
    return out


def _fetch(sid, snap, hit):
    try:
        with es_api._guard("read", wait=READ_WAIT):   # a reload of ES's lists: wait only so long, then the old list
            raw = es_api.games(sid)
    except es_api.EsError:
        _failed["lists"] += 1
        return hit["games"] if hit else []
    if raw is None:                                   # ES dropped the system since its list was read
        return []
    out = _normalise(sid, raw, snap["shown"][sid]["group"])
    if hit:
        _carry(hit["games"], out)
    _store(sid, {"key": snap["keys"][sid], "instance": snap["instance"], "at": time.time(), "games": out})
    return out


def games(home, sid, build=True):
    """The system's games, sorted by name: [{id, name, image, year, genre, players, path, system}]. From memory or the
    disk cache while ES's counts for the system are the same (an old list is served and renewed in the background);
    otherwise read from ES now, or with build=False: None (not read yet). [] for a system ES does not show."""
    snap = _snapshot()
    if sid not in snap["shown"]:
        return []
    hit = _lists.get(sid)
    verdict = _judge(hit, snap, sid)
    if verdict != "fresh":
        newer = _from_disk(sid, hit)
        if newer is not None:
            hit, verdict = newer, _judge(newer, snap, sid)
    if verdict == "fresh":
        return hit["games"]
    if verdict == "stale" and not build:
        _renew_later(sid)
        return hit["games"]
    if not snap["live"]:
        return hit["games"] if hit else []
    if not build:
        return None
    return _fetch(sid, snap, hit)


def _renew_later(sid):
    now = time.monotonic()
    with _lock:
        if now - _renew["last"].get(sid, -RENEW_GAP) < RENEW_GAP:
            return
        _renew["last"][sid] = now
        _renew["pending"].add(sid)
        if _renew["busy"]:
            return
        _renew["busy"] = True
    threading.Thread(target=_renew_loop, name="library-renew", daemon=True).start()


def _renew_loop():
    while True:
        time.sleep(0.5)                               # the Games page asks for every system at once: one run for all
        with _lock:
            sids = sorted(_renew["pending"])
            _renew["pending"].clear()
            if not sids:
                _renew["busy"] = False
                return
        try:
            # ES's menus (scrapes, edits) wait while a game runs, so its lists stay as they are; reading them now
            # would only take CPU from the game, in ES and in the helper. The next ask after RENEW_GAP tries again.
            playing = es_api.running_game() is not None
        except es_api.EsError:
            playing = True                            # ES does not answer: nothing to read from it either
        if playing:
            continue
        if DISK:
            cmd = [sys.executable, os.path.abspath(__file__), "refresh", DISK] + sids
            if shutil.which("nice"):
                cmd = ["nice", "-n", "10"] + cmd
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=300, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        else:                                         # memory only (tests): read here
            snap = _snapshot()
            for sid in sids:
                if sid in snap["shown"] and snap["live"]:
                    _fetch(sid, snap, _lists.get(sid))


def rom_path(s, rid):
    """The path ES starts for a game id, or None if it is not one of the system's games (or no longer there). From
    the lists read before only: it runs in the panel's event loop."""
    hit = _lists.get(s["id"]) or _from_disk(s["id"], None)
    g = next((g for g in hit["games"] if g["id"] == rid), None) if hit else None
    path = g and g.get("path")
    return path if path and os.path.isabs(path) and os.path.exists(path) else None


# ---- box art -------------------------------------------------------------------------------------------------------

def _art_allowed(path, game):
    """Box art may come from the ROM folders (a group's games keep theirs in their own system's folder) or ES's
    config folder (its downloaded media), nowhere else."""
    real = os.path.realpath(path)
    roots = (ROMS, os.path.join(ROMS, game.get("system") or ""), ES_CONFIG)
    return os.path.isfile(real) and any(real.startswith(os.path.join(os.path.realpath(r), "")) for r in roots)


def _resolve_art(sid, game):
    """(asked, path): the game's box art file as ES has it, None when it has none that may be shown. asked is False
    when ES could not tell (down, reloading, or it does not know the game at the moment).
    A page asks for dozens of pictures at once, each in a worker thread of the panel; with ES hung each would hold
    one for TIMEOUT seconds and the panel's other blocking work would queue behind them, so after a failure the
    lookups rest for ART_PAUSE (and warm gets through a hung ES in seconds, not hours)."""
    if time.monotonic() < _art_pause["until"]:
        return False, None
    try:
        with es_api._guard("read", wait=READ_WAIT):
            g = es_api.game(game.get("system") or sid, game["id"], localpaths=True)
    except es_api.EsError:
        _art_pause["until"] = time.monotonic() + ART_PAUSE
        return False, None
    if g is None:          # ES does not know the game just now (its lists reloading?): that says nothing of its art
        return False, None
    for kind in ART_KINDS:
        p = g.get(kind)
        if isinstance(p, str) and p.startswith("/") and _art_allowed(p, game):
            return True, p
    return True, None


def art_source(home, s, game):
    """The picture a game's thumbnail is made from: its box art file, if there is one that may be shown, else None.
    What ES answered is kept in the game's entry, so the page shows its own box for a game without one."""
    img = game.get("image")
    if not img:
        return None
    if not img.startswith(API_ROUTE) and _art_allowed(img, game):
        return img
    asked, path = _resolve_art(s["id"], game)        # not asked yet, or the file went away (renamed by a scrape?)
    if asked:
        game["image"] = path
    return path


def art_shapes():
    """{"system": width / height} of its usual box art, as the last warm run measured it ({} before)."""
    try:
        f = os.path.join(DISK, "art-shapes.json")
        stamp = _stamp(os.stat(f))
        if _shapes.get("file") != stamp:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            _shapes.update(file=stamp, data=data)
        return _shapes["data"]
    except (OSError, ValueError, TypeError):
        return {}


# ---- the helper processes ------------------------------------------------------------------------------------------

def _cli(disk, systems_ttl):
    """A helper process: its own caches, renewed in its own thread, and reads that may wait for ES's reloads."""
    global DISK, SYSTEMS_TTL, READ_WAIT, _sync
    DISK = library.DISK = disk
    SYSTEMS_TTL, READ_WAIT, _sync = systems_ttl, es_api.READ_WAIT, True


def _worker(state):
    # the system list fresh for every job: the panel asks because its own (newer) one says a list changed
    _cli(os.path.join(state, "library"), 0.0)
    for line in sys.stdin:
        ok = False
        try:
            job = json.loads(line)
            if job[0] == "games":
                ok = games(job[1], job[2]) is not None
            elif job[0] == "thumb":
                ok = make_thumb(job[1], job[2], int(job[3]))
        except Exception:
            ok = False
        sys.stdout.write("1\n" if ok else "0\n")
        sys.stdout.flush()


def _refresh(disk, sids):
    # read again whatever the lists' age: the panel found them old, by its own clock and settings
    _cli(disk, 0.0)
    for sid in sids:
        try:
            snap = _snapshot()
            if sid in snap["shown"] and snap["live"]:
                _fetch(sid, snap, _lists.get(sid) or _from_disk(sid, None))
        except Exception:
            pass


def _warm(home, state, width, skip):
    """Every game list, every game's box art file (asked again: a scrape may have renamed it), every missing thumbnail,
    then away with thumbnails no picture needs any more, and the usual shape of each system's box art. Progress on
    stdout as library.py's: "lists N", "thumbs DONE TOTAL MADE", "done MADE TOTAL REMOVED"."""
    _cli(os.path.join(state, "library"), 60.0)
    thumbs = os.path.join(state, "thumbs")
    deadline = time.monotonic() + WARM_ES_WAIT
    while not es_api.alive() and time.monotonic() < deadline:
        time.sleep(5)
    complete = es_api.alive()            # everything came from ES: only then may old thumbnails go
    art, by_system = [], {}
    for s in systems(home):
        sid = s["id"]
        if sid in skip:
            continue
        lst = games(home, sid)
        entry = _lists.get(sid)
        changed = False
        for g in lst:
            if g["image"]:
                asked, path = _resolve_art(sid, g)
                if not asked:
                    complete = False
                elif path != g["image"]:
                    g["image"], changed = path, True
            if g["image"] and not g["image"].startswith(API_ROUTE) and _art_allowed(g["image"], g):
                art.append(g["image"])
                by_system.setdefault(sid, []).append(g["image"])
        if changed and entry is not None and entry["games"] is lst:
            _store(sid, entry)
    complete = complete and not _failed["lists"]
    print("lists %d" % len(art), flush=True)
    made, keep = 0, set()
    for i, src in enumerate(art, 1):
        try:
            out = thumb_file(thumbs, src, width)
        except OSError:
            continue
        keep.add(os.path.basename(out))
        if not os.path.exists(out) and make_thumb(src, out, width):
            made += 1
        if i % 50 == 0 or i == len(art):
            print("thumbs %d %d %d" % (i, len(art), made), flush=True)
    gone = 0
    if complete and keep:
        for f in os.listdir(thumbs) if os.path.isdir(thumbs) else []:
            if f.endswith(".jpg") and f not in keep:
                try:
                    os.remove(os.path.join(thumbs, f))
                    gone += 1
                except OSError:
                    pass
    library._save_shapes(thumbs, width, by_system)
    print("done %d %d %d" % (made, len(art), gone), flush=True)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "worker":
        _worker(sys.argv[2])
    elif len(sys.argv) >= 5 and sys.argv[1] == "warm":
        _warm(sys.argv[2], sys.argv[3], int(sys.argv[4]), set(sys.argv[5:]))
    elif len(sys.argv) >= 4 and sys.argv[1] == "refresh":
        _refresh(sys.argv[2], sys.argv[3:])
    else:
        sys.exit("usage: bat_library.py worker STATE_DIR | warm HOME STATE_DIR WIDTH [SKIP...]"
                 " | refresh DISK SYSTEM...")
