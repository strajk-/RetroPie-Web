"""The games EmulationStation shows, for the panel's game list (www/games.html): systems from es_systems.cfg,
games from each system's ROM folder, names and box art from its gamelist.xml. Read only; nothing here writes
to the ROM folders. Works with Python 3.7 (RetroPie 4.8) and later.

EmulationStation's own rules are followed: es_systems.cfg in ~/.emulationstation first, then /etc; a system's
gamelist.xml in its ROM folder first, then ~/.emulationstation/gamelists/<system>/; only files with one of the
system's extensions count, and gamelist entries for missing files or marked hidden are left out.

Reading a large gamelist.xml takes the Pi a good part of a second, and so does every box art thumbnail made with
ffmpeg. So the slow work happens in helper processes run from this file, never in the panel itself:
  library.py worker STATE_DIR                       jobs from the panel, one JSON line each: ["games", home, id]
                                                    (read a game list into the cache) or ["thumb", src, out, width]
  library.py warm HOME STATE_DIR WIDTH [SKIP...]   everything ahead of time, at the lowest priority: every game list,
                                                    then every missing thumbnail
Game lists are kept in STATE_DIR/library as JSON, until the ROM folder or its gamelist.xml changes. Thumbnails
are made with Pillow (about ten times faster than starting ffmpeg for each), with ffmpeg as the fallback."""
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

# Folders inside ROM folders that hold scraped media, not games: skipped while looking for ROMs.
MEDIA_DIRS = {"boxart", "box2dfront", "covers", "fanart", "images", "manuals", "marquees", "media", "mixart",
              "screenshots", "snap", "snaps", "titles", "videos", "wheel", "downloaded_images", "downloaded_videos"}
MAX_FILES = 50000
DISK = None                    # the folder for game lists read before (control.py sets it); None: memory only
HIDDEN_SYSTEMS = {"retropie"}  # RetroPie's settings menu: not games
CARD = (11, 13, 17)            # the Games page's card colour: what transparent box art is laid on
_cache = {}


def es_dir(home):
    return os.path.join(home, ".emulationstation")


def systems(home):
    """[{id, name, path, extensions, command}] as es_systems.cfg defines them (paths with ~ use `home`)."""
    for f in (os.path.join(es_dir(home), "es_systems.cfg"), "/etc/emulationstation/es_systems.cfg"):
        if os.path.isfile(f):
            break
    else:
        return []
    key = ("systems", f, os.path.getmtime(f))
    if key in _cache:
        return _cache[key]
    out = []
    for s in ET.parse(f).getroot().findall("system"):
        sid, path = (s.findtext("name") or "").strip(), (s.findtext("path") or "").strip()
        if not sid or not path:
            continue
        if path == "~" or path.startswith("~/"):
            path = home + path[1:]
        out.append({"id": sid, "name": (s.findtext("fullname") or sid).strip(), "path": os.path.normpath(path),
                    "extensions": (s.findtext("extension") or "").split(), "command": (s.findtext("command") or "").strip()})
    _cache[key] = out
    return out


def system(home, sid):
    return next((s for s in systems(home) if s["id"] == sid), None)


def _gamelist_path(home, s):
    for f in (os.path.join(s["path"], "gamelist.xml"), os.path.join(es_dir(home), "gamelists", s["id"], "gamelist.xml")):
        if os.path.isfile(f):
            return f
    return None


def _rom_files(s):
    """ROM files under the system's folder (relative paths), as EmulationStation would find them."""
    exts = tuple(s["extensions"])
    found = []
    for root, dirs, files in os.walk(s["path"], followlinks=True):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in MEDIA_DIRS)
        for name in files:
            if not name.startswith(".") and (not exts or name.endswith(exts)):
                found.append(os.path.relpath(os.path.join(root, name), s["path"]).replace(os.sep, "/"))
                if len(found) >= MAX_FILES:
                    return found
    return found


def _resolve(base, value, home):
    """A gamelist path (./x relative to the ROM folder, ~/x, or absolute) as an absolute path."""
    if not value:
        return None
    if value == "~" or value.startswith("~/"):
        value = home + value[1:]
    return os.path.normpath(value if os.path.isabs(value) else os.path.join(base, value))


def _disk_file(sid):
    return os.path.join(DISK, re.sub(r"[^A-Za-z0-9_.-]", "_", sid) + ".json")


def _remember(sid, key, out):
    # keep one version per system. The panel reads several systems at once in threads: loop over a snapshot of
    # the keys (list() takes it in one step), or another thread adding to the cache breaks the loop.
    for k in list(_cache):
        if k[0] == "games" and k[1] == sid and k != key:
            _cache.pop(k, None)
    _cache[key] = out


def games(home, sid, build=True):
    """The system's games, sorted by name: [{id, name, image, year, genre, players}]. `id` is the ROM's path
    inside the ROM folder; `image` an absolute path or None. From memory or the disk cache when the ROM folder
    and its gamelist.xml did not change; otherwise read now, or with build=False: None (not read yet)."""
    s = system(home, sid)
    if not s or not os.path.isdir(s["path"]):
        return []
    gl = _gamelist_path(home, s)
    key = ("games", sid, s["path"], os.path.getmtime(s["path"]), gl, gl and os.path.getmtime(gl))
    hit = _cache.get(key)                 # one step: another thread may drop it in between
    if hit is not None:
        return hit
    if DISK:
        try:
            with open(_disk_file(sid), encoding="utf-8") as f:
                d = json.load(f)
            if d.get("key") == list(key[2:]):
                _remember(sid, key, d["games"])
                return d["games"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if not build:
        return None
    out = _read_games(home, s, gl)
    _remember(sid, key, out)
    if DISK:
        try:
            os.makedirs(DISK, exist_ok=True)
            tmp = "%s.%d.part" % (_disk_file(sid), os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"key": list(key[2:]), "games": out}, f, separators=(",", ":"))
            os.replace(tmp, _disk_file(sid))
        except OSError:
            pass
    return out


def _read_games(home, s, gl):
    meta = {}
    if gl:
        try:
            root = ET.parse(gl).getroot()
        except ET.ParseError:
            root = None
        for g in (root.findall("game") if root is not None else []):
            path = _resolve(s["path"], g.findtext("path"), home)
            if not path:
                continue
            if (g.findtext("hidden") or "").strip().lower() == "true":
                meta[path] = {"hidden": True}
                continue
            date = (g.findtext("releasedate") or "").strip()
            meta[path] = {"name": (g.findtext("name") or "").strip(),
                          "image": _resolve(s["path"], (g.findtext("image") or g.findtext("thumbnail") or "").strip(), home),
                          "year": date[:4] if re.match(r"\d{4}", date) else "",
                          "genre": (g.findtext("genre") or "").strip(), "players": (g.findtext("players") or "").strip()}
    out = []
    for rel in _rom_files(s):
        m = meta.get(os.path.normpath(os.path.join(s["path"], rel)), {})
        if m.get("hidden"):
            continue
        stem = os.path.splitext(os.path.basename(rel))[0]
        out.append({"id": rel, "name": m.get("name") or stem, "image": m.get("image"),
                    "year": m.get("year", ""), "genre": m.get("genre", ""), "players": m.get("players", "")})
    out.sort(key=lambda g: (g["name"].casefold(), g["id"]))
    return out


def rom_path(s, rid):
    """The ROM file for a game id, or None if it is not one of the system's games (no way out of its folder)."""
    path = os.path.normpath(os.path.join(s["path"], rid))
    if not path.startswith(os.path.join(s["path"], "")) or not os.path.isfile(path):
        return None
    if s["extensions"] and not path.endswith(tuple(s["extensions"])):
        return None
    return path


def image_allowed(home, s, path):
    """Box art may come from the ROM folder or EmulationStation's own image folder, nowhere else."""
    real = os.path.realpath(path)
    roots = [os.path.realpath(s["path"]), os.path.realpath(os.path.join(home, ".emulationstation"))]
    return os.path.isfile(real) and any(real.startswith(os.path.join(r, "")) for r in roots)


def art_source(home, s, game):
    """The picture a game's thumbnail is made from: its box art, if it may be shown (image_allowed), else None."""
    return game["image"] if game["image"] and image_allowed(home, s, game["image"]) else None


def thumb_file(thumb_dir, src, width):
    """Where the thumbnail of `src` is kept: named after the file, its date and the width (a new picture: a new file)."""
    key = hashlib.sha1(("%s|%s|%s" % (src, os.path.getmtime(src), width)).encode()).hexdigest()
    return os.path.join(thumb_dir, key + ".jpg")


def make_thumb(src, out, width):
    """A small JPEG of the box art at `out`, with Pillow, or ffmpeg where Pillow cannot. True when it is there."""
    if os.path.exists(out):
        return True
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = "%s.%d.part.jpg" % (out, os.getpid())
    try:
        try:
            _pillow_thumb(src, tmp, width)
        except Exception:                 # no Pillow, or a picture it cannot read
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-vf", "scale=%d:-2" % width,
                                "-frames:v", "1", "-q:v", "5", tmp],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if r.returncode != 0 or not os.path.exists(tmp):
                return False
        os.replace(tmp, out)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _pillow_thumb(src, dst, width):
    from PIL import Image
    with Image.open(src) as im:
        im.draft("RGB", (width, width * 4))             # JPEG: decoded at a reduced size already
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, CARD)          # transparent corners: the card's colour, not black
            flat.paste(im, mask=im.split()[3])
            im = flat
        else:
            im = im.convert("RGB")
        im.thumbnail((width, width * 4), Image.BILINEAR)
        im.save(dst, "JPEG", quality=82)


def _worker(state):
    global DISK
    DISK = os.path.join(state, "library")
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


def _warm(home, state, width, skip):
    """Every game list, then every missing thumbnail, then away with thumbnails no picture needs any more, and the
    usual shape of each system's box art; progress on stdout ("lists N", "thumbs DONE TOTAL MADE",
    "done MADE TOTAL REMOVED")."""
    global DISK
    DISK = os.path.join(state, "library")
    thumbs = os.path.join(state, "thumbs")
    art, by_system = [], {}
    for s in systems(home):
        if s["id"] in skip or not os.path.isdir(s["path"]):
            continue
        for g in games(home, s["id"]):
            if g["image"] and image_allowed(home, s, g["image"]):
                art.append(g["image"])
                by_system.setdefault(s["id"], []).append(g["image"])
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
    if keep:          # thumbnails of pictures that changed or went away (none found: a ROM drive away, keep all)
        for f in os.listdir(thumbs) if os.path.isdir(thumbs) else []:
            if f.endswith(".jpg") and f not in keep:
                try:
                    os.remove(os.path.join(thumbs, f))
                    gone += 1
                except OSError:
                    pass
    _save_shapes(thumbs, width, by_system)
    print("done %d %d %d" % (made, len(art), gone), flush=True)


def _jpeg_size(path):
    """(width, height) from a JPEG's header (its frame marker), without reading the picture."""
    with open(path, "rb") as f:
        if f.read(2) != b"\xff\xd8":
            return None
        while True:
            b = f.read(1)
            while b and b != b"\xff":
                b = f.read(1)
            while b == b"\xff":
                b = f.read(1)
            if not b or b in (b"\xd9", b"\xda"):
                return None
            n = int.from_bytes(f.read(2), "big")
            if b[0] in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = int.from_bytes(f.read(3)[1:], "big"), int.from_bytes(f.read(2), "big")
                return (w, h) if w and h else None
            f.seek(n - 2, 1)


def _save_shapes(thumbs, width, by_system):
    """The usual shape of each system's box art (the median width / height of its thumbnails), so the Games page
    can give every card the same box: {"system": ratio} in DISK/art-shapes.json."""
    shapes = {}
    for sid, srcs in by_system.items():
        ratios = []
        for src in srcs[:: max(1, len(srcs) // 300)]:        # a few hundred tell the shape well enough
            try:
                size = _jpeg_size(thumb_file(thumbs, src, width))
            except OSError:
                continue
            if size:
                ratios.append(size[0] / size[1])
        if ratios:
            ratios.sort()
            shapes[sid] = round(ratios[len(ratios) // 2], 3)
    try:
        tmp = os.path.join(DISK, "art-shapes.json.%d.part" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(shapes, f)
        os.replace(tmp, os.path.join(DISK, "art-shapes.json"))
    except OSError:
        pass


def art_shapes():
    """{"system": width / height} of its usual box art, as the last preparation measured it ({} before)."""
    try:
        f = os.path.join(DISK, "art-shapes.json")
        key = ("shapes", os.path.getmtime(f))
        if key not in _cache:
            with open(f, encoding="utf-8") as fh:
                _cache[key] = json.load(fh)
        return _cache[key]
    except (OSError, ValueError, TypeError):
        return {}


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "worker":
        _worker(sys.argv[2])
    elif len(sys.argv) >= 5 and sys.argv[1] == "warm":
        _warm(sys.argv[2], sys.argv[3], int(sys.argv[4]), set(sys.argv[5:]))
    else:
        sys.exit("usage: library.py worker STATE_DIR | warm HOME STATE_DIR WIDTH [SKIP...]")
