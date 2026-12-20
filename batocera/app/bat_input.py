"""Batocera: the controllers group of arcade_platform.INTERFACE, the backend of the cabinet controls page
(control.py's /api/cabinet, apply and undo). platform_retropie.py has the RetroPie twin of every name here.

How Batocera 44 does controls, and so what the page's targets mean here:
- EmulationStation (ES) reads the user's es_input.cfg (ES_INPUT_WRITE), then the shipped, read-only
  /usr/share/emulationstation/es_input.cfg, and uses the first entry that matches a plugged controller. The same
  entry is used for the menus AND, through batocera-launch, for the binds of every game: at each start it writes
  input_playerN_* into RetroArch's config from the entry of whichever controller is player N. So the
  "EmulationStation" target changes the games' defaults too (where "All platforms" has nothing of its own). Writes
  go into the user file only; a controller that only the shipped file knows is copied into it first, under the same
  deviceName and GUID, so ES keeps finding it. ES (and evmapy, Batocera's hotkey reader) also need code= on every
  button, axis and hat: the evdev code, which ES computes only in its own setup screen. Without it evmapy leaves
  that input out of the hotkeys.
- There are no RetroArch joypad profiles on Batocera (its RetroArch never reads them), so the panel keeps RetroPie's
  per-controller-type settings itself, in TYPES_FILE: for each controller type, the "All platforms (default)" binds
  and the "Hotkeys in games" (Hotkey, and the Hotkey + button pairs) that differ from what Batocera derives from the
  type's es_input.cfg entry and from hotkeys.keys. profiles() shows Batocera's own values with those on top. The
  menus never see them: the launcher's game hook (GAME_HOOK, bat_layer.py) applies them to one game at a time, for
  each player by that player's controller type, as RetroArch settings below the platform's own file, and the pairs
  of player 1's type as an evmapy keys file (Batocera's hotkeys are evmapy's Hotkey + button pairs, for player 1
  only, the same as RetroArch's hotkeys on RetroPie). A pair names the other button by its ES input name in
  evmapy, so it can only be a button that has a function in the type's entry, and a button has one pair.
- Per platform, batocera-launch hands /userdata/system/configs/retroarch/<system>.cfg to RetroArch with
  --appendconfig, after its generated config, so input_playerN_* lines there win over the generated binds (and
  over batocera.conf's <system>.retroarch.* passthrough keys, which systems() reads to show what applies).
  batocera.conf is not written: ES keeps its own copy in memory and saves it without a lock, and the page's
  backups and Undo restore whole files under CONFIG_ROOT. RetroArch's "nul" in that file means "no bind" (Batocera
  turns RetroArch's autoconfig off, so nothing fills in), not "the default": render_systems() removes the lines
  instead, so "Back to the default" gives the platform Batocera's binds again.
- Player N is the N-th controller in ES's order (es_settings.cfg INPUT P{n}PATH / GUID / NAME, then the others by
  their USB or bluetooth port), which batocera-launch passes on to RetroArch.
- ES reads es_input.cfg again whenever a joystick appears or disappears: reload_es_input() plugs a throwaway
  virtual joystick in and out, so a save takes effect without restarting ES. Except the first time: ES caches
  which files exist, so an ES that started before the panel created the user file never reads it; that save
  restarts ES once. Games get the binds from ES's memory (/tmp/es_input_players.cfg), so they need the reload too.
- The launcher's gameStart / gameStop script (GAME_HOOK) applies the per-type settings to the game (bat_layer.py),
  and for button combinations asks control.py's Takeover, which makes a copy of every controller; takeover_route()
  then mounts each copy over its controller's device file for the game (see takeover_plan).

Python 3.14 (Batocera only). Standard library only, plus python-evdev for reload_es_input(); the controllers are
read from sysfs, so nothing here opens them (takeover_route grabs the ones control.py opened)."""
import copy
import ctypes
import json
import logging
import os
import re
import struct
import subprocess
import time
import xml.etree.ElementTree as ET

import bat_games
import es_api
from cfgfiles import HOTKEYS, PROFILE_KEY_RE, RA_FUNCS, SYSTEM_KEY_RE, SYSTEM_RE, ra_read, ra_update

log = logging.getLogger("arcade-control")

CONFIG_ROOT = "/userdata/system/configs"
ES_INPUT_WRITE = CONFIG_ROOT + "/emulationstation/es_input.cfg"
ES_INPUT_SHIPPED = "/usr/share/emulationstation/es_input.cfg"
ES_SETTINGS = CONFIG_ROOT + "/emulationstation/es_settings.cfg"
ES_SYSTEMS = ("/usr/share/emulationstation/es_systems.cfg",)     # and the user's es_systems_*.cfg
ES_SYSTEMS_USER = CONFIG_ROOT + "/emulationstation"
RA_APPEND_DIR = CONFIG_ROOT + "/retroarch"                          # <system>.cfg: batocera-launch's --appendconfig
BATOCERA_CONF = "/userdata/system/batocera.conf"
LAUNCH_DEFAULTS = ("/usr/share/batocera/launch/defaults/config-arch.yml",    # the first that names it wins
                   "/usr/share/batocera/launch/defaults/config.yml")
HOTKEYS_KEYS = (CONFIG_ROOT + "/hotkeys.keys", "/usr/share/evmapy/hotkeys.keys")   # a user file replaces the stock
# the panel's own per-controller-type settings (see the docstring): {"types": {deviceName: {RetroArch key: value}}}.
# Under CONFIG_ROOT, so the page's backups and Undo cover it like Batocera's own files.
TYPES_FILE = CONFIG_ROOT + "/retropie-web/controller-types.json"
ROMS = "/userdata/roms"
SYS_INPUT = "/sys/class/input"

COMBOS_UNAVAILABLE = None
# the launcher's game script (batocera/scripts/retropie_web), and the release copy it comes back from if it is gone
GAME_HOOK = "/userdata/system/scripts/retropie_web"
GAME_HOOK_SOURCE = os.path.join(os.environ.get("ARCADE_BASE", "/userdata/system/retropie-web"),
                                "state", "installed", "batocera", "scripts", "retropie_web")
MS_BIND, MNT_DETACH = 0x1000, 2                                    # mount(2), umount2(2)
# During a game with combinations the copies stand in for the controllers under the controllers' device files (see
# takeover_plan), so their own device files must be nothing to anyone: no input device for udev's users (SDL, and so
# EmulationStation and the launcher's controller monitor; RetroArch; X). SDL takes a device without any ID_INPUT_*
# class for a joystick by its buttons unless it has an ID_CLASS, hence that one. Late in the order, after the rules
# that mark joysticks.
COPY_RULE = "/run/udev/rules.d/99-zz-retropie-web-copies.rules"
COPY_RULE_TEXT = ("# RetroPie-Web: the panel's copies of the controllers in a game with button combinations (they stand in\n"
                  "# for the controllers under the controllers' own device files): no input devices of their own\n"
                  'SUBSYSTEM=="input", ATTRS{phys}=="arcade-panel-copy", ENV{ID_INPUT}="", ENV{ID_INPUT_JOYSTICK}="", '
                  'ENV{ID_INPUT_KEY}="", ENV{ID_CLASS}="arcade-panel-copy"\n')

MAX_PLAYERS = 8                 # ES's own limit is higher; the page shows 4 players
BTN_JOYSTICK, KEY_MAX, ABS_MAX = 0x120, 0x2ff, 0x3f
ABS_HAT0X, ABS_HAT3Y = 0x10, 0x17
HAT_DIRS = {1: "up", 2: "right", 4: "down", 8: "left"}             # ES's hat values, RetroArch's names
HAT_VALUES = {v: k for k, v in HAT_DIRS.items()}
# a RetroPad function -> the ES input batocera-launch binds it from (batocera_launch_libretro emulator.py)
RA_TO_ES = {f: f for f in RA_FUNCS}
RA_TO_ES.update({"l": "pageup", "r": "pagedown"})
# evmapy's hotkeys.keys targets (Hotkey + one button) -> RetroArch's name for the same hotkey
HOTKEY_TARGETS = {"KEY_EXIT": "exit_emulator", "KEY_MENU": "menu_toggle", "KEY_SAVE": "save_state",
                  "KEY_SEND": "load_state", "KEY_RESTART": "reset", "KEY_NEXT": "state_slot_increase",
                  "KEY_PREVIOUS": "state_slot_decrease", "KEY_PAUSE": "pause_toggle",
                  "KEY_FASTFORWARD": "hold_fast_forward"}
PAIR_KEYS = {fn: key for key, fn in HOTKEY_TARGETS.items()}
PAIR_FUNCS = tuple(f for f in HOTKEYS if f in PAIR_KEYS)          # the page's pairs, in its order
BIND_RE = re.compile(r"(nul|\d{1,2}|[+-]\d{1,2}|h\d(up|down|left|right))$")   # a value the page may send
# the buttons a hotkeys.keys pair can name, in the order Batocera's own hotkey list shows them
PAIR_BUTTONS = ("start", "select", "up", "down", "left", "right", "a", "b", "x", "y", "pageup", "pagedown", "l2", "r2",
                "l3", "r3")
JOYPAD_INDEX_RE = re.compile(r"input_player([1-4])_joypad_index$")
# the throwaway joystick that makes ES read es_input.cfg again; ES shows "<name> connected" and "... disconnected"
NUDGE_NAME, NUDGE_PHYS = "Arcade Panel controls", "arcade-panel-nudge"
NUDGE_SECONDS = 1.0             # how long it stays: ES polls SDL's events once a frame
# when the panel made the user es_input.cfg (RAM, so a reboot, which restarts ES too, forgets it)
CREATED_MARK = "/var/run/retropie-web-es-input-created"


# ------------------------------------------------------------------------------------------ small file readers
_cache = {}


def _cached(path, parse):
    """parse(path) again only when the file changed (ES's shipped files are big and never change)."""
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    hit = _cache.get((path, parse))
    if hit and hit[0] == key:
        return hit[1]
    value = parse(path) if key else parse(None)
    _cache[(path, parse)] = (key, value)
    return value


def _read(path):
    if not path:                     # _cached passes None when the file is gone (it may go between two checks)
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _parse_conf(path):
    """batocera.conf: key -> value of its plain `key=value` lines (comments and blank lines skipped)."""
    out = {}
    for line in (_read(path) or "").splitlines() if path else ():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _conf():
    return _cached(BATOCERA_CONF, _parse_conf)


def _parse_defaults(path):
    """The launcher's defaults YAML: {system: emulator}. Its layout is fixed (`snes:` then `  emulator: libretro`),
    so lines are enough."""
    out, system = {}, None
    for line in (_read(path) or "").splitlines() if path else ():
        line = line.split("#", 1)[0].rstrip()
        m = re.match(r"([A-Za-z0-9_.+-]+):\s*$", line)
        if m:
            system = m.group(1)
            continue
        m = re.match(r"\s+emulator:\s*(\S+)\s*$", line)
        if m and system:
            out.setdefault(system, m.group(1).strip("'\""))
    return out


def _xml_root(path):
    """The root element (comments kept, so a rewrite keeps them), or None."""
    if not path:
        return None
    try:
        return ET.parse(path, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()
    except (OSError, ET.ParseError):
        return None


def _es_settings(path):
    root = _xml_root(path)
    return {} if root is None else {s.get("name"): s.get("value") or "" for s in root if s.get("name")}


# ------------------------------------------------------------------------------------------ the plugged joysticks
def _sysfs(path):
    s = _read(path)
    return None if s is None else s.rstrip("\n")


def _bits(text):
    """A sysfs capability bitmap ("1f 0 ffff0000...", the highest word first) -> the set bit numbers."""
    word = struct.calcsize("P") * 8                  # the kernel's long, the same as ours on Batocera's targets
    out = set()
    for i, w in enumerate(reversed((text or "").split())):
        v = int(w, 16)
        out.update(i * word + b for b in range(word) if v >> b & 1)
    return out


def _guid(bus, vendor, product, version, name):
    """A Linux joystick's GUID as Batocera 44's ES reports it (seen in its -pNguid arguments): SDL's layout without
    the name CRC that SDL 2.26+ puts into bytes 2-3, like the shipped es_input.cfg has them."""
    if vendor:
        tail = struct.pack("<6H", vendor, 0, product, 0, version, 0)
    else:                                            # no ids: SDL keeps the start of the name instead
        tail = (name.encode("utf-8", "replace")[:11] + b"\0" * 12)[:12]
    return (struct.pack("<2H", bus, 0) + tail).hex()


def _sort_path(syspath):
    """ES's getSortDevicePath: the nearest bluetooth parent, else the nearest USB parent (the interface, e.g.
    .../1-1.3:1.0), else the event device itself (virtual devices)."""
    found = {}
    p = os.path.dirname(syspath)
    while p.startswith("/sys/devices/"):
        try:
            sub = os.path.basename(os.path.realpath(os.path.join(p, "subsystem")))
        except OSError:
            sub = ""
        if sub in ("bluetooth", "usb"):
            found.setdefault(sub, p)
        p = os.path.dirname(p)
    return found.get("bluetooth") or found.get("usb") or syspath


def _joysticks():
    """The joysticks plugged in now, read from sysfs (nothing is opened): the devices with a button in
    BTN_JOYSTICK..0x13f, as control.py's joysticks() counts them. Each: path, event (its number), syspath, name,
    phys, keys, absaxes (the codes it has), guid (as ES reports it), sort (ES's sort path)."""
    out = []
    try:
        names = os.listdir(SYS_INPUT)
    except OSError:
        return out
    for n in names:
        m = re.match(r"event(\d+)$", n)
        if not m:
            continue
        dev = os.path.join(SYS_INPUT, n, "device")
        keys = _bits(_sysfs(os.path.join(dev, "capabilities", "key")))
        if not any(0x120 <= k <= 0x13f for k in keys):
            continue
        try:
            bus, vendor, product, version = (int(_sysfs(os.path.join(dev, "id", k)) or "0", 16)
                                             for k in ("bustype", "vendor", "product", "version"))
        except ValueError:
            continue
        name = _sysfs(os.path.join(dev, "name")) or ""
        syspath = os.path.realpath(os.path.join(SYS_INPUT, n))
        out.append({"path": "/dev/input/" + n, "event": int(m.group(1)), "syspath": syspath, "name": name,
                    "phys": _sysfs(os.path.join(dev, "phys")) or "", "keys": keys,
                    "absaxes": _bits(_sysfs(os.path.join(dev, "capabilities", "abs"))),
                    "guid": _guid(bus, vendor, product, version, name), "sort": _sort_path(syspath)})
    out.sort(key=lambda d: d["event"])
    return out


def _codes(dev):
    """{(type, ES id): evdev code} for a joystick, numbered the way SDL (and so ES) numbers them: buttons from
    BTN_JOYSTICK up, then the codes below it; axes in code order, hats apart; hats by their ABS_HATnX pair."""
    out, n = {}, 0
    for rng in (range(BTN_JOYSTICK, KEY_MAX), range(0, BTN_JOYSTICK)):
        for c in rng:
            if c in dev["keys"]:
                out[("button", n)] = c
                n += 1
    n = 0
    for c in sorted(dev["absaxes"]):
        if not ABS_HAT0X <= c <= ABS_HAT3Y and c < ABS_MAX:
            out[("axis", n)] = c
            n += 1
    n = 0
    for c in range(ABS_HAT0X, ABS_HAT3Y, 2):
        if c in dev["absaxes"] or c + 1 in dev["absaxes"]:
            out[("hat", n)] = c                      # SDL_JoystickHatEventCodeById: the pair's X code
            n += 1
    return out


# ------------------------------------------------------------------------------------------ es_input.cfg
def _entries(root):
    """The joystick <inputConfig> elements of an es_input root: [(element, deviceName, deviceGUID)]."""
    if root is None:
        return []
    return [(c, c.get("deviceName") or "", c.get("deviceGUID") or "") for c in root.findall("inputConfig")
            if c.get("type") == "joystick"]


def _shipped_entries(path):
    return _entries(_xml_root(path))


def _match(entries, dev, approximate):
    """ES's tryLoadInputConfig for one file: GUID and name, then (approximate) the GUID alone, then the name alone.
    (ES also tries the GUID without SDL's name CRC, which changes nothing here: its GUIDs come without one.)"""
    for e in entries:
        if e[2] == dev["guid"] and e[1] == dev["name"]:
            return e
    if approximate:
        for e in entries:
            if e[2] == dev["guid"]:
                return e
        for e in entries:
            if e[1] == dev["name"]:
                return e
    return None


def _resolve(user, shipped, devs):
    """Which entry ES uses for each plugged joystick (InputManager::loadInputConfig: user exact, shipped exact,
    user approximate, shipped approximate): {id(dev): ("user"|"shipped", entry)}."""
    out = {}
    for d in devs:
        for source, entries, approx in (("user", user, False), ("shipped", shipped, False),
                                        ("user", user, True), ("shipped", shipped, True)):
            e = _match(entries, d, approx)
            if e:
                out[id(d)] = (source, e)
                break
    return out


def _inputs(cfg):
    """{name: {"type", "id", "value"}} of an <inputConfig>, the shape the page compares with its own."""
    out = {}
    for i in cfg.findall("input"):
        try:
            out.setdefault(i.get("name"), {"type": i.get("type"), "id": int(i.get("id")),
                                           "value": int(i.get("value"))})
        except (TypeError, ValueError):
            pass
    return out


def _state(user_root=None, devs=None):
    """The configs the page can edit: [(deviceName, source, entry, plugged device or None)], the plugged
    controllers first (in ES's player order, by the controller's own name, which the page looks them up by),
    then the user file's other entries. A name appears once: two controllers of one type share a config."""
    if user_root is None:
        user_root = _xml_root(ES_INPUT_WRITE if os.path.exists(ES_INPUT_WRITE) else None)
    devs = _joysticks() if devs is None else devs
    user = _entries(user_root)
    shipped = _cached(ES_INPUT_SHIPPED, _shipped_entries)
    which = _resolve(user, shipped, devs)
    order = {d["path"]: i for i, d in enumerate(_es_order(devs, which))}
    out, seen = [], set()
    for d in sorted(devs, key=lambda d: order.get(d["path"], len(order))):
        if id(d) in which and d["name"] not in seen:
            seen.add(d["name"])
            source, e = which[id(d)]
            out.append((d["name"], source, e, d))
    for e in user:
        if e[1] not in seen:
            seen.add(e[1])
            out.append((e[1], "user", e, None))
    return out


def es_configs():
    """{deviceName: {"guid", "inputs": {name: {type, id, value}}, "source": "user"|"shipped"}}: the entry ES uses
    for every plugged joystick, and the user file's other entries. Shipped entries of controllers that are not
    plugged are left out (there are hundreds). code= stays in the file and is kept by render_es_input."""
    return {name: {"guid": e[2], "inputs": _inputs(e[0]), "source": source} for name, source, e, _ in _state()}


def _attrs(el, items):
    el.attrib.clear()
    el.attrib.update(items)


def _code_for(cfg, inp, old, dev):
    """The evdev code for an ES input: kept when the input is the same button as before; else from the plugged
    controller; else from another input of the entry on the same button (l3 and hotkey often share one)."""
    if old is not None and old.get("type") == inp["type"] and old.get("id") == str(inp["id"]) and old.get("code"):
        return old.get("code")
    if dev is not None:
        code = _codes(dev).get((inp["type"], inp["id"]))
        if code is not None:
            return str(code)
    for i in cfg.findall("input"):
        if i.get("type") == inp["type"] and i.get("id") == str(inp["id"]) and i.get("code"):
            return i.get("code")
    return None


def _apply_es(changes):
    """The user es_input.cfg's root with {deviceName: {input: {type, id, value} or None}} applied, plus whether
    the file exists yet."""
    exists = os.path.exists(ES_INPUT_WRITE)
    root = _xml_root(ES_INPUT_WRITE) if exists else None
    if exists and root is None:
        raise ValueError("EmulationStation's controller file %s cannot be read; it was left alone." % ES_INPUT_WRITE)
    if root is None:
        root = ET.Element("inputList")
    state = {name: (source, e, dev) for name, source, e, dev in _state(root)}
    for name, inputs in changes.items():
        if name not in state:
            raise ValueError(f"EmulationStation has no configuration for {name!r}; set it up there once first")
        source, (cfg, cfg_name, cfg_guid), dev = state[name]
        if source == "shipped":
            # into the user file, as ES itself would save it, under the controller's own name and GUID (the same
            # as the shipped entry's, unless ES took that one only by a near match): the user file wins from now on
            cfg = copy.deepcopy(cfg)
            _attrs(cfg, {"type": "joystick", "deviceName": dev["name"] if dev else cfg_name,
                         "deviceGUID": dev["guid"] if dev else cfg_guid})
            root.append(cfg)
            state[name] = ("user", (cfg, cfg.get("deviceName"), cfg_guid), dev)
        for fn, inp in inputs.items():
            existing = [i for i in cfg.findall("input") if i.get("name") == fn]
            for extra in existing[1:] if inp is not None else existing:
                cfg.remove(extra)
            if inp is None:
                continue
            old = existing[0] if existing else None
            code = _code_for(cfg, inp, old, dev)
            if code is None:
                raise ValueError(f"Plug in {name.strip()!r} to change its {fn}: Batocera needs the input's event "
                                 "code, which is read from the controller.")
            attrs = {"name": fn, "type": inp["type"], "id": str(inp["id"]), "value": str(inp["value"]), "code": code}
            if old is not None:                  # change it where it is, so the file changes as little as possible
                _attrs(old, attrs)
            else:                                # ES writes the inputs sorted by name
                after = [i for i in cfg.findall("input") if (i.get("name") or "") > fn]
                el = ET.Element("input", attrs)
                if after:
                    cfg.insert(list(cfg).index(after[0]), el)
                else:
                    cfg.append(el)
    return root, exists


def _esc(s):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    return re.sub(r"[\x00-\x1f]", lambda m: "&#%d;" % ord(m.group()), s)


def _serialize(el, depth, out):
    """pugixml's default output, as ES writes the file: tab indents, attributes in order, " />" when empty."""
    pad = "\t" * depth
    if el.tag is ET.Comment:
        out.append("%s<!--%s-->\n" % (pad, el.text or ""))
        return
    attrs = "".join(' %s="%s"' % (k, _esc(v)) for k, v in el.attrib.items())
    if len(el) == 0:
        out.append("%s<%s%s />\n" % (pad, el.tag, attrs))
        return
    out.append("%s<%s%s>\n" % (pad, el.tag, attrs))
    for child in el:
        _serialize(child, depth + 1, out)
    out.append("%s</%s>\n" % (pad, el.tag))


def _xml_bytes(root):
    out = ['<?xml version="1.0"?>\n']
    _serialize(root, 0, out)
    return "".join(out).encode("utf-8")


def _render(changes):
    root, exists = _apply_es(changes)
    data = _xml_bytes(root)
    if not exists:
        # control.py backs every file up before it writes: an empty list is the "before" (ES then uses the shipped
        # file, as it did); Undo puts it back
        with open(ES_INPUT_WRITE, "x") as f:
            f.write('<?xml version="1.0"?>\n<inputList />\n')
        os.chmod(ES_INPUT_WRITE, 0o644)
        try:                                       # see reload_es_input: this ES may not know the file exists
            with open(CREATED_MARK, "w") as f:
                f.write("%f\n" % time.time())
        except OSError:
            pass
    return data


def render_es_input(es_ch):
    """The user es_input.cfg's new content (bytes) with es_ch = {deviceName: {input: {type, id, value} or None}}."""
    return _render(es_ch)


# ------------------------------------------------------------------------------------------ "profiles"
def _ra(inp):
    """An ES input as RetroArch's bind, the way batocera-launch writes it: (suffix, value). The numbers are ES's
    (SDL's) as they are; RetroArch's udev driver numbers the same for encoders and gamepads."""
    if inp["type"] == "axis":
        return "axis", ("-" if inp["value"] < 0 else "+") + str(inp["id"])
    if inp["type"] == "hat":
        return "btn", "h%d%s" % (inp["id"], HAT_DIRS.get(inp["value"], "up"))
    return "btn", str(inp["id"])


def _es_input(btn, axis):
    """A RetroArch _btn/_axis pair -> the ES input, or None for no bind."""
    if btn and btn != "nul":
        m = re.match(r"h(\d)(up|down|left|right)$", btn)
        if m:
            return {"type": "hat", "id": int(m.group(1)), "value": HAT_VALUES[m.group(2)]}
        if btn.isdigit():
            return {"type": "button", "id": int(btn), "value": 1}
    if axis and axis != "nul":
        m = re.match(r"([+-])(\d+)$", axis)
        if m:
            return {"type": "axis", "id": int(m.group(2)), "value": -1 if m.group(1) == "-" else 1}
    return None


def _phys(inp):
    """One physical input, comparable: (type, id, value); a button's value is always 1."""
    return (inp["type"], inp["id"], 1 if inp["type"] == "button" else inp["value"])


def _as_input(phys):
    return {"type": phys[0], "id": phys[1], "value": phys[2]}


def usable(inputs):
    """An entry's inputs ({name: {type, id, value}}, in the entry's order) that are a button, axis or hat."""
    return {n: i for n, i in inputs.items() if i.get("type") in ("button", "axis", "hat")}


def name_for(inputs, phys):
    """What evmapy can call that input of the entry in a pair: the first of PAIR_BUTTONS on it, or None (evmapy
    names a controller's inputs by their ES names)."""
    return next((b for b in PAIR_BUTTONS if b in inputs and _phys(inputs[b]) == phys), None)


def _parse_actions(path):
    """actions_player1 of an evmapy keys file: a list of dicts ([] when there is none)."""
    try:
        data = json.loads(_read(path) or "")
    except ValueError:
        return []
    actions = data.get("actions_player1") if isinstance(data, dict) else None
    return [a for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []


def hotkey_actions():
    """actions_player1 of the hotkeys.keys evmapy uses (the user's, else Batocera's own). Do not change it."""
    path = next((p for p in HOTKEYS_KEYS if os.path.isfile(p)), None)
    return _cached(path, _parse_actions) if path else []


def pair_of(action):
    """(the other input's ES name, the key) of an action that presses one key on Hotkey + one input, else None."""
    trig, target = action.get("trigger"), action.get("target")
    target = [target] if isinstance(target, str) else target
    if (action.get("type") != "key" or not isinstance(trig, list) or len(trig) != 2 or "hotkey" not in trig
            or not isinstance(target, list) or len(target) != 1
            or not all(isinstance(t, str) for t in trig + target)):
        return None
    other = trig[1] if trig[0] == "hotkey" else trig[0]
    return None if other == "hotkey" else (other, target[0])


def _has(over, fn):
    return f"input_{fn}_btn" in over or f"input_{fn}_axis" in over


def over_input(over, fn):
    """The ES input of a function the type has a setting for (None: no bind)."""
    return _es_input(over.get(f"input_{fn}_btn"), over.get(f"input_{fn}_axis"))


def _nameable(inputs, inp):
    """inp when evmapy can use it in a pair (it has a function in the entry, see name_for), else None."""
    return inp if inp is not None and name_for(inputs, _phys(inp)) else None


def type_hotkey(inputs, over):
    """The type's Hotkey in games: its own setting, else the entry's hotkey (None: none). A setting on a control that
    has no function in the entry (any more: the menus changed since) counts as none, as it does in games: evmapy
    cannot name that control, so Batocera's own Hotkey stays (bat_layer.evmapy_actions)."""
    entry = inputs.get("hotkey")
    if not _has(over, "enable_hotkey"):
        return entry
    hotkey = over_input(over, "enable_hotkey")
    if hotkey is not None and entry is not None and _phys(hotkey) == _phys(entry):
        return hotkey
    return _nameable(inputs, hotkey) or entry


def type_pairs(inputs, hotkey, over, actions):
    """What Hotkey + another input does in games for a controller type: {phys: evmapy key}. hotkeys.keys' pairs (by
    the entry's names, as evmapy reads them), then the type's own settings in over: each function off the input it
    had and onto its own, replacing what that one did (a button has one pair; render_profiles switches the one it
    replaces off, so two settings never share an input). A setting on a control that has no function in the entry
    (any more) is left out, as in games: evmapy cannot name it, so the function stays Batocera's. Nothing without a
    Hotkey, and never Hotkey + itself (evmapy drops such a trigger)."""
    if hotkey is None:
        return {}
    out = {}
    for a in actions:
        pair = pair_of(a)
        if pair and pair[0] in inputs:
            out.setdefault(_phys(inputs[pair[0]]), pair[1])
    for fn in PAIR_FUNCS:
        if _has(over, fn):
            inp = over_input(over, fn)
            if inp is not None and _nameable(inputs, inp) is None:
                continue
            key = PAIR_KEYS[fn]
            for p in [p for p, k in out.items() if k == key]:
                del out[p]
            if inp is not None:
                out.pop(_phys(inp), None)
                out[_phys(inp)] = key
    out.pop(_phys(hotkey), None)
    return out


def type_view(inputs, over, actions):
    """(binds, hotkey, pairs): what a controller type does in games, for the page in RetroArch's terms
    (input_<function>_btn|_axis) and for the game hook. inputs: the type's es_input.cfg entry (Batocera's own
    binds); over: the panel's settings for that type (TYPES_FILE); actions: hotkey_actions()."""
    inputs = usable(inputs)
    binds = {}
    for fn in RA_FUNCS:
        if _has(over, fn):
            for s in ("btn", "axis"):
                binds[f"input_{fn}_{s}"] = over.get(f"input_{fn}_{s}", "nul")
        elif RA_TO_ES[fn] in inputs:
            suffix, value = _ra(inputs[RA_TO_ES[fn]])
            binds[f"input_{fn}_{suffix}"] = value
    hotkey = type_hotkey(inputs, over)
    pairs = type_pairs(inputs, hotkey, over, actions)
    if hotkey is not None:
        suffix, value = _ra(hotkey)
        binds[f"input_enable_hotkey_{suffix}"] = value
    for fn in PAIR_FUNCS:
        p = next((p for p, k in pairs.items() if k == PAIR_KEYS[fn]), None)
        if p is not None:
            suffix, value = _ra(_as_input(p))
            binds[f"input_{fn}_{suffix}"] = value
    return binds, hotkey, pairs


def _parse_types(path):
    """TYPES_FILE as {deviceName: {RetroArch key: value}} (only what the page may set), {} without the file, None
    when it is there but is no such file."""
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return None
    types = data.get("types") if isinstance(data, dict) else None
    if not isinstance(types, dict):
        return None
    out = {}
    for name, binds in types.items():
        if isinstance(binds, dict):
            ok = {k: v for k, v in binds.items() if isinstance(k, str) and PROFILE_KEY_RE.match(k)
                  and isinstance(v, str) and BIND_RE.match(v)}
            if ok:
                out[name] = ok
    return out


def controller_types(strict=False):
    """The panel's settings per controller type (TYPES_FILE). Do not change what it returns. strict: ValueError
    when the file cannot be read, rather than no settings."""
    types = _cached(TYPES_FILE, _parse_types)
    if types is None:
        if strict:
            raise ValueError(f"{TYPES_FILE} cannot be read; it was left alone.")
        return {}
    return types


def _types_bytes(types):
    """TYPES_FILE's content. With no settings it has the line ' "types": {}', which the game hook looks for to skip
    Python before a game (batocera/scripts/retropie_web): keep that layout."""
    return (json.dumps({"types": {n: dict(sorted(types[n].items())) for n in sorted(types)}}, indent=1,
                       ensure_ascii=False) + "\n").encode("utf-8")


def profiles():
    """{deviceName: {"file", "binds"}}: each controller type's binds in games (RetroArch's per-controller defaults on
    RetroPie): Batocera's own, from its es_input.cfg entry and hotkeys.keys, with the panel's settings for that type
    on top (see the module's docstring), as input_<function>_btn|_axis."""
    types, actions = controller_types(), hotkey_actions()
    out = {}
    for name, cfg in es_configs().items():
        binds = type_view(cfg["inputs"], types.get(name, {}), actions)[0]
        out[name] = {"file": TYPES_FILE, "binds": binds, "source": cfg["source"]}
    return out


def _minimal(inputs, over, actions):
    """over without what changes nothing: a bind the same as the entry's, Hotkey on the entry's own hotkey, a pair
    that hotkeys.keys gives anyway. Such a setting goes, so the type follows Batocera's own again there."""
    over = dict(over)

    def drop(o, fn):
        return {k: v for k, v in o.items() if k not in (f"input_{fn}_btn", f"input_{fn}_axis")}
    for fn in RA_FUNCS:
        if _has(over, fn) and over_input(over, fn) == inputs.get(RA_TO_ES[fn]):
            over = drop(over, fn)
    if _has(over, "enable_hotkey"):
        own, trial = type_hotkey(inputs, over), type_hotkey(inputs, drop(over, "enable_hotkey"))
        if (own is None) == (trial is None) and (own is None or _phys(own) == _phys(trial)):
            over = drop(over, "enable_hotkey")
    hotkey = type_hotkey(inputs, over)
    for fn in PAIR_FUNCS:
        if _has(over, fn):
            trial = drop(over, fn)
            if type_pairs(inputs, hotkey, trial, actions) == type_pairs(inputs, hotkey, over, actions):
                over = trial
    return over


# the page's names of the Hotkeys in games (setup.html's HK_FN), for messages
PAIR_TITLES = {"exit_emulator": "Exit game", "menu_toggle": "RetroArch menu", "save_state": "Save state",
               "load_state": "Load state", "reset": "Reset game", "state_slot_increase": "Save slot +",
               "state_slot_decrease": "Save slot -", "pause_toggle": "Pause", "hold_fast_forward": "Fast forward"}


def render_profiles(prof_ch, profs):
    """{TYPES_FILE: new content} for changes of the "All platforms (default)" and "Hotkeys in games" targets, or {}
    when nothing changes. Only the panel's own per-type file is written: neither the menus (es_input.cfg) nor
    Batocera's hotkeys.keys change; the game hook applies the settings in games (bat_layer.py).
    A button has one hotkey on Batocera: a hotkey (or Hotkey itself) moved onto a button that has one the panel set
    switches that one off, so the newest move wins and the old one cannot come back later by itself. Two hotkeys
    moved onto one button in the same save are refused."""
    if not prof_ch:
        return {}
    before = controller_types(strict=True)
    types = copy.deepcopy(before)
    configs, actions = es_configs(), hotkey_actions()
    for name, binds in prof_ch.items():
        inputs = usable(configs.get(name, {}).get("inputs", {}))
        over = dict(types.get(name, {}))
        current = profs[name]["binds"]
        funcs = {re.sub(r"^input_|_(btn|axis)$", "", k) for k in binds}
        for fn in sorted(funcs - set(RA_FUNCS) - set(HOTKEYS)):
            raise ValueError(f"unknown setting input_{fn}")
        changed, new_pairs = set(), {}                       # new_pairs: {function: input} set in this save
        for fn in [f for f in RA_FUNCS + HOTKEYS if f in funcs]:
            new = {s: binds.get(f"input_{fn}_{s}", current.get(f"input_{fn}_{s}", "nul")) for s in ("btn", "axis")}
            old = {s: current.get(f"input_{fn}_{s}", "nul") for s in ("btn", "axis")}
            inp = _es_input(new["btn"], new["axis"])
            if inp == _es_input(old["btn"], old["axis"]):
                continue
            changed.add(fn)
            if inp is not None and (fn in PAIR_KEYS or fn == "enable_hotkey"):
                for g in PAIR_FUNCS:                         # what the panel had put on that button goes off
                    there = over_input(over, g) if g != fn and _has(over, g) else None
                    if there is None or _phys(there) != _phys(inp):
                        continue
                    if g in new_pairs:
                        raise ValueError(f"{PAIR_TITLES[g]} and {PAIR_TITLES.get(fn, 'Hotkey')} cannot both be on "
                                         "that button: on Batocera a button has one hotkey. Pick another button "
                                         "for one of them.")
                    over[f"input_{g}_btn"] = over[f"input_{g}_axis"] = "nul"
            value = {"btn": "nul", "axis": "nul"}
            if inp is not None:
                suffix, v = _ra(inp)
                value[suffix] = v
            over[f"input_{fn}_btn"], over[f"input_{fn}_axis"] = value["btn"], value["axis"]
            if fn in PAIR_KEYS and inp is not None:
                new_pairs[fn] = inp
        if not changed:                                      # nothing for this type: its settings stay as they are
            continue
        if "enable_hotkey" in changed:
            hotkey = over_input(over, "enable_hotkey")
            if hotkey is None:
                raise ValueError("On Batocera every hotkey is Hotkey + another button, so Hotkey needs a button: "
                                 "pick one for it.")
            if (inputs.get("hotkey") is None or _phys(hotkey) != _phys(inputs["hotkey"])) \
                    and name_for(inputs, _phys(hotkey)) is None:
                raise ValueError(f"On Batocera, Hotkey in games has to be one of {name.strip()!r}'s buttons in "
                                 "EmulationStation, and that control has no function there: give it one under "
                                 "EmulationStation (menus) first.")
        hotkey = type_hotkey(inputs, over)
        if new_pairs and hotkey is None:
            raise ValueError("On Batocera a hotkey is Hotkey + another button: give Hotkey a button first.")
        for inp in new_pairs.values():
            if _phys(inp) == _phys(hotkey):
                raise ValueError("That is the Hotkey button itself: on Batocera a hotkey is Hotkey + another button.")
            if name_for(inputs, _phys(inp)) is None:
                raise ValueError(f"On Batocera a hotkey is Hotkey + one of {name.strip()!r}'s buttons in "
                                 "EmulationStation, and that control has no function there: give it one under "
                                 "EmulationStation (menus) first.")
        over = _minimal(inputs, over, actions)
        if over:
            types[name] = over
        else:
            types.pop(name, None)
    if types == before:
        return {}
    if types:
        try:
            ensure_game_hooks()              # the hook applies the settings in games: without it, nothing is saved
        except OSError as ex:
            raise ValueError(f"Not saved, because games would not get it: {ex}")
    if not os.path.exists(TYPES_FILE):
        # control.py backs every file up before it writes: no settings is the "before" (Undo puts it back)
        os.makedirs(os.path.dirname(TYPES_FILE), exist_ok=True)
        with open(TYPES_FILE, "xb") as f:
            f.write(_types_bytes({}))
        os.chmod(TYPES_FILE, 0o644)
    return {TYPES_FILE: _types_bytes(types)}


# ------------------------------------------------------------------------------------------ platforms
def _parse_systems(path):
    """{id: {"name", "path", "exts", "emulators"}} of one es_systems file."""
    out = {}
    root = _xml_root(path)
    for s in root.findall("system") if root is not None else ():
        sid = (s.findtext("name") or "").strip()
        if sid:
            out[sid] = {"name": (s.findtext("fullname") or sid).strip(),
                        "path": (s.findtext("path") or os.path.join(ROMS, sid)).strip(),
                        "exts": tuple((s.findtext("extension") or "").lower().split()),
                        "emulators": [e.get("name") for e in s.iter("emulator") if e.get("name")]}
    return out


def _known_systems():
    """ES's es_systems.cfg and the user's es_systems_*.cfg, which ES merges in (a later file wins for a system it
    names again)."""
    files = list(ES_SYSTEMS)
    try:
        files += sorted(os.path.join(ES_SYSTEMS_USER, f) for f in os.listdir(ES_SYSTEMS_USER)
                        if re.match(r"es_systems_.*\.cfg$", f))
    except OSError:
        pass
    out = {}
    for path in files:
        out.update(_cached(path, _parse_systems))
    return out


def _uses_retroarch(sid, info, conf):
    """True when the platform's games run in RetroArch: batocera.conf's <system>.emulator, else the launcher's
    defaults, else the first emulator ES lists."""
    emulator = conf.get(sid + ".emulator")
    if not emulator:
        for path in LAUNCH_DEFAULTS:
            emulator = _cached(path, _parse_defaults).get(sid)
            if emulator:
                break
    return (emulator or (info["emulators"] or [""])[0]) == "libretro"


def _rom_counts(known):
    """Games per platform as ES counts them (its API), else the ROM files on disk."""
    try:
        return {s["name"]: int(s.get("totalGames") or 0) for s in es_api.systems() if not s.get("collection")}
    except (es_api.EsError, ValueError, TypeError, KeyError):
        pass
    out = {}
    for sid, info in known.items():
        try:
            out[sid] = sum(1 for e in os.scandir(info["path"]) if not e.name.startswith(".")
                           and (not info["exts"] or e.name.lower().endswith(info["exts"])))
        except OSError:
            pass
    return out


def system_cfg(sid):
    """The platform's RetroArch append file (batocera-launch's --appendconfig), made empty if missing so the
    backup has a "before" for Undo. An empty file changes nothing in games."""
    if not SYSTEM_RE.match(sid or ""):
        raise ValueError(f"bad platform {sid!r}")
    path = os.path.join(RA_APPEND_DIR, sid + ".cfg")
    if not os.path.exists(path):
        os.makedirs(RA_APPEND_DIR, exist_ok=True)
        with open(path, "a"):
            pass
        os.chmod(path, 0o644)
    return path


def systems():
    """[{"id", "name", "roms", "binds", "ports"}]: the platforms whose games run in RetroArch and have games, and
    every platform that already has an append file. binds are what applies on top of Batocera's own: batocera.conf's
    global. and <system>.retroarch.input_playerN_* passthrough keys, then the append file (which wins). ports maps
    input_playerN_joypad_index, when one is set, to the page's port numbers (the order of joystick_order)."""
    conf = _conf()
    known = _known_systems()
    counts = _rom_counts(known)
    devs = None
    out = []
    for sid in sorted(known):
        if not SYSTEM_RE.match(sid):
            continue
        path = os.path.join(RA_APPEND_DIR, sid + ".cfg")
        own = os.path.isfile(path)
        if not own and not (counts.get(sid) and _uses_retroarch(sid, known[sid], conf)):
            continue
        values = {}
        for prefix in ("global.retroarch.", sid + ".retroarch."):
            values.update({k[len(prefix):]: v for k, v in conf.items() if k.startswith(prefix)})
        if own:
            values.update(ra_read(path))
        binds = {k: v for k, v in values.items() if SYSTEM_KEY_RE.match(k)}
        ports = {}
        for k, v in values.items():
            if JOYPAD_INDEX_RE.match(k):
                if devs is None:
                    devs = _joysticks()
                ports[k] = _page_port(v, devs)
        out.append({"id": sid, "name": known[sid]["name"], "roms": counts.get(sid, 0), "binds": binds,
                    "ports": ports})
    return out


def _page_port(index, devs):
    """A RetroArch joypad index (Batocera's RetroArch numbers joypads by their event number) -> the page's port
    of that controller, so the page finds the right one; the index as it is when no controller has it."""
    try:
        n = int(index)
        dev = sorted(devs, key=lambda d: d["event"])[n] if n >= 0 else None
    except (ValueError, IndexError):
        dev = None
    if dev is None:
        return index
    order = _es_order(devs)
    return str(next((i for i, d in enumerate(order) if d["path"] == dev["path"]), index))


def render_systems(sys_ch):
    """{append file: new content} for {platform: {key: value}}, for the files that really change: like
    cfgfiles.ra_rewrite, except that a function whose _btn and _axis both end up "nul" loses both lines, so
    Batocera's own bind applies again (in the append file "nul" would leave the button with no bind at all). A
    platform whose file would not change gets no file either: an unchanged save writes nothing."""
    out = {}
    for sid, changes in sys_ch.items():
        if not SYSTEM_RE.match(sid or ""):
            raise ValueError(f"bad platform {sid!r}")
        path = os.path.join(RA_APPEND_DIR, sid + ".cfg")
        try:
            with open(path, encoding="utf-8") as f:     # strict: a user's own file is never silently re-encoded
                text = f.read()
        except FileNotFoundError:
            text = ""
        except UnicodeDecodeError:
            raise ValueError(f"{path} is not UTF-8 text; it was left alone.") from None
        current = ra_read(path)
        drop, keep = set(), {}
        for k, v in changes.items():
            m = re.match(r"(input_player\d+_\w+?)_(btn|axis)$", k)
            if m:
                other = m.group(1) + ("_axis" if m.group(2) == "btn" else "_btn")
                if v == "nul" and changes.get(other, current.get(other, "nul")) == "nul":
                    drop.update((k, other))
                    continue
            keep[k] = v
        lines = [line for line in text.splitlines(keepends=True)
                 if not (re.match(r"\s*([A-Za-z0-9_]+)\s*=", line) or [None, None])[1] in drop]
        new = ra_update("".join(lines), {k: v for k, v in keep.items() if k not in drop})
        if new != text:
            system_cfg(sid)              # only now: the empty file is the backup's "before", for Undo
            out[path] = new.encode()
    return out


def joypad_driver():
    """RetroArch's joypad driver: batocera-launch sets udev at every start, unless batocera.conf passes another
    one through (global.retroarch.input_joypad_driver)."""
    return _conf().get("global.retroarch.input_joypad_driver") or "udev"


# ------------------------------------------------------------------------------------------ player order
def _es_order(devs, which=None):
    """The joysticks in ES's player order (InputManager::computePlayersConfigs): the configured ones sorted by
    their sort path, then the device index; the players es_settings.cfg pins by PATH, then GUID and NAME, then
    NAME; the rest to the free players in that order; holes filled as ES fills them. The controllers ES has no
    config for are no player: they come last."""
    if which is None:
        root = _xml_root(ES_INPUT_WRITE if os.path.exists(ES_INPUT_WRITE) else None)
        which = _resolve(_entries(root), _cached(ES_INPUT_SHIPPED, _shipped_entries), devs)
    settings = _cached(ES_SETTINGS, _es_settings)
    free = sorted((d for d in devs if id(d) in which), key=lambda d: (d["sort"], d["event"]))
    unconfigured = sorted((d for d in devs if id(d) not in which), key=lambda d: (d["sort"], d["event"]))
    players = {}

    def pin(test):
        for p in range(MAX_PLAYERS):
            if p in players:
                continue
            for d in free:
                if test(p + 1, d):
                    players[p] = d
                    free.remove(d)
                    break

    def get(n, what):
        return settings.get(f"INPUT P{n}{what}", "")

    pin(lambda n, d: bool(get(n, "PATH")) and get(n, "PATH") == d["sort"])
    pin(lambda n, d: get(n, "NAME") == d["name"] and get(n, "GUID") == d["guid"])
    pin(lambda n, d: get(n, "NAME") == d["name"])
    pin(lambda n, d: True)
    for p in range(MAX_PLAYERS):                   # as ES does it, std::map operator[] included
        if p in players:
            continue
        for rep in range(MAX_PLAYERS, p, -1):
            if players.setdefault(p, None) is None and players.setdefault(rep, None) is not None:
                players[p], players[rep] = players[rep], None
    return [players[p] for p in sorted(players) if players[p] is not None] + free + unconfigured


def joystick_order(found):
    """control.py's joysticks() in the order ES gives them players (batocera-launch passes that on to RetroArch),
    so port N is player N+1 in games."""
    order = {d["path"]: i for i, d in enumerate(_es_order(_joysticks()))}
    return sorted(found, key=lambda d: (order.get(d["path"], len(order)), d["syspath"]))


def es_players():
    """The controllers ES hands a game it starts (InputManager::configureEmulators), for bat_outside, which starts a
    game while ES is away: [{"player", "index", "guid", "name", "nbbuttons", "nbhats", "nbaxes", "devicepath",
    "inputs"}], the joysticks ES has a config for, in its player order. `index` is the joystick's place among all of
    them by event number: so ES numbers them (a pad plugged in again gets its old event number and index back, seen on
    the test VM), and batocera-launch hands it on as RetroArch's joypad index. The button, hat and axis counts are
    SDL's (_codes), `inputs` the es_input.cfg entry ES uses (an Element). The panel's copies for button combinations
    are left out: udev hides them from SDL."""
    devs = [d for d in _joysticks() if d["phys"] != "arcade-panel-copy"]
    root = _xml_root(ES_INPUT_WRITE if os.path.exists(ES_INPUT_WRITE) else None)
    which = _resolve(_entries(root), _cached(ES_INPUT_SHIPPED, _shipped_entries), devs)
    rank = {d["path"]: i for i, d in enumerate(sorted(devs, key=lambda d: d["event"]))}
    out = []
    for d in _es_order(devs, which):
        if id(d) not in which or len(out) >= MAX_PLAYERS:
            continue
        kinds = [k[0] for k in _codes(d)]
        out.append({"player": len(out) + 1, "index": rank[d["path"]], "guid": d["guid"], "name": d["name"],
                    "nbbuttons": kinds.count("button"), "nbhats": kinds.count("hat"), "nbaxes": kinds.count("axis"),
                    "devicepath": d["path"], "inputs": which[id(d)][1][0]})
    return out


def es_players_xml(players):
    """/tmp/es_input_players.cfg as ES writes it at a start: each player's config under its own name and GUID."""
    root = ET.Element("inputList")
    for p in players:
        el = ET.SubElement(root, "inputConfig", {"type": "joystick", "deviceName": p["name"], "deviceGUID": p["guid"]})
        for i in p["inputs"].findall("input"):
            el.append(ET.Element("input", dict(i.attrib)))
    ET.indent(root, "\t")
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def is_virtual(syspath, phys):
    """True for the panel's own virtual devices (the copies made for button combinations, the reload nudge, the
    uinput menu pad) and for the other helpers made with python-evdev's default phys (Batocera's hotkey and evmapy
    devices): none of them is a controller. Every other joystick counts as one, virtual or not, because ES gives
    it a player like any other (that includes the test VM's simulated encoders and userspace drivers)."""
    return "/virtual/" in syspath and (phys.startswith("arcade-panel") or phys == "py-evdev-uinput")


# ------------------------------------------------------------------------------------------ button combinations
def ensure_game_hooks():
    """The launcher's game script (GAME_HOOK, batocera/scripts/retropie_web) tells the panel when a game starts and
    ends. The installer puts it in place; if it has gone since, it comes back from the release kept for Repair."""
    if os.access(GAME_HOOK, os.X_OK):
        return
    if not os.path.isfile(GAME_HOOK_SOURCE):
        raise OSError(f"{GAME_HOOK} is missing; install the panel again (Admin Panel > System > Repair)")
    os.makedirs(os.path.dirname(GAME_HOOK), exist_ok=True)
    with open(GAME_HOOK_SOURCE, "rb") as f:
        data = f.read()
    with open(GAME_HOOK + ".arcade-new", "wb") as f:
        f.write(data)
    os.chmod(GAME_HOOK + ".arcade-new", 0o755)
    os.replace(GAME_HOOK + ".arcade-new", GAME_HOOK)


def _libc():
    global _LIBC
    if _LIBC is None:
        _LIBC = ctypes.CDLL(None, use_errno=True)
    return _LIBC


_LIBC = None


def _input_mounts():
    """The mount points on input device files: only the panel mounts anything there (its copies)."""
    out = []
    try:
        with open("/proc/self/mountinfo") as f:
            for line in f:
                p = line.split()
                if len(p) > 4 and re.fullmatch(r"/dev/input/event\d+", p[4]):
                    out.append(p[4])
    except OSError:
        pass
    return out


def _emulator_up():
    """True when RetroArch runs: it opened its controllers when it started and would never look at the copies."""
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/comm", "rb") as f:
                    if f.read() == b"retroarch\n":
                        return True
            except OSError:
                pass
    return False


def _hide_copies():
    """Put COPY_RULE in place (udev's rules live in RAM on Batocera) before any copy is made: udev applies a rule when
    a device appears."""
    try:
        with open(COPY_RULE) as f:
            if f.read() == COPY_RULE_TEXT:
                return
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(COPY_RULE), exist_ok=True)
        with open(COPY_RULE + ".arcade-new", "w") as f:
            f.write(COPY_RULE_TEXT)
        os.replace(COPY_RULE + ".arcade-new", COPY_RULE)
        subprocess.run(["udevadm", "control", "--reload"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError) as ex:
        # the copies then also show up as controllers of their own (EmulationStation says so on the screen);
        # RetroArch still takes each one once, by its device number
        log.warning("button combinations: cannot hide the copies from udev: %s", ex)


def takeover_plan(opened):
    """A game with button combinations is about to start (the gameStart hook) and control.py is about to make a copy
    of every real joystick. RetroArch runs as root here, so RetroPie's way (only root may open the real ones) hides
    nothing. Instead each copy is mounted over its joystick's device file for the game: whatever opens the joystick
    by its path from then on, RetroArch and evmapy (Batocera's hotkeys) alike, opens the copy in its place. The
    players, RetroArch's joypad indexes and the hotkeys stay exactly as Batocera set them up for the real ones, and
    EmulationStation keeps the real ones it has open. The copies' own device files are kept from everyone (COPY_RULE),
    so nothing sees an extra controller. None when RetroArch runs already (the panel restarted during such a game):
    it opened its controllers when it started and would not open them again."""
    if _emulator_up():
        return None
    _hide_copies()
    return {"bound": [o["info"]["path"] for o in opened]}


def takeover_route(state, opened):
    """Mount each copy over its joystick's device file, and grab the real joystick: control.py opened it before, so
    it alone reads it from now on and passes its presses on to the copy."""
    for o, path in zip(opened, state["bound"]):
        copy = getattr(o["ui"], "device", None)
        if copy is None or not os.path.exists(copy.path):
            raise OSError(f"the copy of {path} has no device file")
        if _libc().mount(copy.path.encode(), path.encode(), None, MS_BIND, None) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), path)
        o["dev"].grab()


def takeover_unroute(state):
    """Every joystick's own device file back (also after a crash, so also mounts the note does not name: nothing else
    mounts over input devices). A copy mounted twice is unmounted twice."""
    for path in _input_mounts():
        for _ in range(4):
            if _libc().umount2(path.encode(), MNT_DETACH) != 0 or path not in _input_mounts():
                break


def _es_started():
    """When EmulationStation started (seconds since the epoch), or None when it does not run."""
    pid = bat_games.es_pid()
    if pid is None:
        return None
    try:
        with open("/proc/stat") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
        with open(f"/proc/{pid}/stat") as f:
            ticks = int(f.read().rsplit(")", 1)[1].split()[19])     # field 22, starttime
    except (OSError, StopIteration, IndexError, ValueError):
        return None
    return btime + ticks / os.sysconf("SC_CLK_TCK")


def reload_restarts_es():
    """True when reload_es_input() has to restart EmulationStation rather than nudge it: the panel made the user
    es_input.cfg after ES started. ES remembers which files exist (its file cache), so that ES never looks at the
    file, however often controllers come and go."""
    try:
        created = os.stat(CREATED_MARK).st_mtime
    except OSError:
        return False
    started = _es_started()
    return started is not None and created >= started - 1


def reload_es_input():
    """Make EmulationStation use es_input.cfg as saved, without a game running: ES rebuilds every controller's
    config from the files whenever a joystick appears or disappears, so a throwaway virtual joystick is plugged in
    for a second (ES shows it connect and disconnect). When ES cannot know the file yet (reload_restarts_es), or no
    virtual joystick can be made, ES is restarted instead (bat_games.restart_es: /quit, and its loop starts it
    again). Returns None, or why it could not be done. Blocks for about 1.5 s: call it in a worker thread.
    Refused while a game runs or starts (Batocera's launcher runs from before /runningGame says so until after it
    says it ended): RetroArch and evmapy would see the extra joystick, and ES would act only once the game ends."""
    busy = "A game is running; EmulationStation can read the new controls after it."
    if bat_games.game_running():
        return busy
    try:
        if es_api.running_game() is not None:
            return busy
    except es_api.EsDown:
        return None                                # ES reads the file when it starts again
    except es_api.EsError as ex:
        return str(ex)
    ui = None
    if not reload_restarts_es():
        try:
            from evdev import AbsInfo, UInput, ecodes as e
            ui = UInput({e.EV_KEY: [e.BTN_TRIGGER, e.BTN_THUMB],
                         e.EV_ABS: [(e.ABS_X, AbsInfo(0, -1, 1, 0, 0, 0)), (e.ABS_Y, AbsInfo(0, -1, 1, 0, 0, 0))]},
                        name=NUDGE_NAME, vendor=0, product=0, version=1, bustype=e.BUS_VIRTUAL, phys=NUDGE_PHYS)
        except Exception:                          # no evdev, no /dev/uinput: restart ES instead
            ui = None
    if ui is None:
        pid = bat_games.es_pid()
        if pid is None:
            return None                            # ES reads the file when its loop starts it again
        err = bat_games.restart_es(pid)
        if err:
            return err
        try:
            os.remove(CREATED_MARK)                # the new ES knows the file
        except OSError:
            pass
        return None
    try:
        time.sleep(NUDGE_SECONDS)
    finally:
        ui.close()
    time.sleep(0.3)
    return None
