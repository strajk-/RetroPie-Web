"""Batocera: the cabinet page's settings per controller type ("All platforms (default)" and "Hotkeys in games",
bat_input.TYPES_FILE), applied to one game. On RetroPie, RetroArch keeps these per controller type itself (its
joypad profiles); Batocera has nothing like it, so the panel's game hook (batocera/scripts/retropie_web, run by the
launcher batocera-launch just before a game starts and just after it ends) runs this:

    python3 bat_layer.py start LAUNCHER_PID SYSTEM EMULATOR CORE ROM
    python3 bat_layer.py end

At gameStart the launcher has read which controller each player has (its own -pNname / -pNguid / -pNdevicepath
arguments, read here from /proc/LAUNCHER_PID/cmdline: it is the hook's parent), but it has not yet written
RetroArch's config or merged evmapy's keys files. For this game only, "start" then writes:
- RetroArch: for each player whose controller type has settings, its input_playerN_* binds (and player 1's Hotkey,
  input_enable_hotkey_btn, as Batocera sets it from player 1's controller) into a per-game file that batocera-launch
  gives RetroArch with --appendconfig after its own config: the first free one of configs/retroarch/<system>/<game>
  .cfg, <game file>.cfg, then /userdata/overlays/<system>/... Settings this game has of its own (the platform's
  <system>.cfg, the other per-game files, batocera.conf's retroarch.* keys for it) are left out, so they still win,
  as a platform's own setting wins over the per-controller default on RetroPie.
- evmapy (Batocera's hotkeys, for player 1 only): the Hotkey + button pairs of player 1's controller type, as a keys
  file that evmapy reads before hotkeys.keys (the first free one of configs/evmapy/any.keys, <emulator>.keys,
  <system>.keys): each trigger that does something else for this type than hotkeys.keys says, "target": [] for one
  that does nothing for it. Triggers another keys file of this game names are left out (those files still win).
Only files that do not exist are written. They are noted in STATE/game-layer.json before they are written; "end"
(or the next "start", after a crash) removes exactly those (when they still hold what was written), and the folders
made for them when they are empty again. Nothing is left once the game has ended.

Python 3.14 (Batocera only), standard library only. Errors never stop the game: the hook ignores the exit code."""
import hashlib
import json
import logging
import os
import sys

import bat_games
import bat_input as I
from cfgfiles import RA_FUNCS, ra_read

log = logging.getLogger("retropie-web")
STATE = os.environ.get("STATE_DIRECTORY", "/userdata/system/retropie-web/state")
NOTE = os.path.join(STATE, "game-layer.json")
ES_PLAYERS = "/tmp/es_input_players.cfg"             # ES writes the entries of this game's players there
OVERLAYS = "/userdata/overlays"
EVMAPY_DIR = I.CONFIG_ROOT + "/evmapy"
EVMAPY_SHARE = "/usr/share/evmapy"
MAX_PLAYERS = 8
HEADER = ("# RetroPie-Web: this game's buttons per controller type (the cabinet controls page's All platforms and\n"
          "# Hotkeys in games). Written when the game started; removed when it ends.\n")


# ------------------------------------------------------------------------------------------ the game and its players
def _launcher_args(pid):
    """{-option: value} of batocera-launch's command line, or None when pid is not batocera-launch."""
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            argv = f.read().decode("utf-8", "surrogateescape").split("\0")
    except (OSError, ValueError):
        return None
    if not any(os.path.basename(a) == "batocera-launch" for a in argv[:3]):
        return None
    out = {}
    for i, a in enumerate(argv[:-1]):
        if a.startswith("-") and a not in out:
            out[a] = argv[i + 1]
    return out


def _roots():
    """The es_input files batocera-launch reads, in its order: this game's players, the user's, Batocera's own."""
    out = []
    for path in (ES_PLAYERS, I.ES_INPUT_WRITE, I.ES_INPUT_SHIPPED):
        root = I._xml_root(path if os.path.isfile(path) else None)
        if root is not None:
            out.append(root)
    return out


def _entry(roots, name, guid):
    """The entry batocera-launch uses for a player (its _find_input_config): GUID and name, then GUID, then name."""
    for test in (lambda c: c.get("deviceGUID") == guid and c.get("deviceName") == name,
                 lambda c: c.get("deviceGUID") == guid, lambda c: c.get("deviceName") == name):
        for root in roots:
            for c in root.findall("inputConfig"):
                if test(c):
                    return c
    return None


def _sysfs_name(devicepath):
    try:
        with open(f"/sys/class/input/{os.path.basename(devicepath)}/device/name", encoding="utf-8",
                  errors="replace") as f:
            return f.read().rstrip("\n")
    except OSError:
        return None


def players(args, types):
    """[{"n", "type", "inputs"}] for the players of this game: n from 1, type the name of its settings in types (by
    the controller's own name, as the page shows it, else the launcher's, else its entry's), inputs its entry's."""
    roots, out = None, []
    for n in range(1, MAX_PLAYERS + 1):
        name, guid, path = (args.get(f"-p{n}{k}") for k in ("name", "guid", "devicepath"))
        if name is None or guid is None or path is None or args.get(f"-p{n}index") is None:
            continue
        if roots is None:
            roots = _roots()
        entry = _entry(roots, name, guid)
        if entry is None:
            continue
        names = (_sysfs_name(path), name, entry.get("deviceName"))
        out.append({"n": n, "type": next((t for t in names if t in types), None), "inputs": I._inputs(entry)})
    return out


# ------------------------------------------------------------------------------------------ RetroArch
def _ra_files(system, rom):
    """batocera-launch's --appendconfig files for this game, in its order (batocera_launch_libretro emulator.py)."""
    base = os.path.basename(rom.rstrip("/"))
    stem = os.path.splitext(base)[0]                 # the launcher's rom.id: Path(rom).stem
    return [os.path.join(I.RA_APPEND_DIR, system + ".cfg"),
            os.path.join(I.RA_APPEND_DIR, system, base + ".cfg"), os.path.join(I.RA_APPEND_DIR, system, stem + ".cfg"),
            os.path.join(OVERLAYS, system, base + ".cfg"), os.path.join(OVERLAYS, system, stem + ".cfg")]


def own_settings(system, rom):
    """The RetroArch keys this game has settings of its own for: in its append files, and batocera.conf's
    retroarch.* keys for it (game, folder, platform, global), which batocera-launch writes into its config."""
    keys = set()
    for path in _ra_files(system, rom):
        if os.path.isfile(path):
            keys.update(ra_read(path))
    name = os.path.basename(rom.rstrip("/")).replace("=", "").replace("#", "")
    sections = (f'{system}["{name}"]', f'{system}.folder["{os.path.dirname(rom.rstrip("/"))}"]', system, "global")
    for key in I._conf():
        for s in sections:
            if key.startswith(s + ".retroarch."):
                keys.add(key[len(s) + len(".retroarch."):])
    return keys


def ra_lines(plist, types, own):
    """{RetroArch key: value} for this game: each player's type settings (input_playerN_*), and player 1's Hotkey;
    a function this game has a setting of its own for is left out (both its _btn and _axis)."""
    out = {}
    for p in plist:
        over = types.get(p["type"]) or {}
        n = p["n"]
        for fn in RA_FUNCS:
            keys = (f"input_player{n}_{fn}_btn", f"input_player{n}_{fn}_axis")
            if I._has(over, fn) and not own.intersection(keys):
                out[keys[0]] = over.get(f"input_{fn}_btn", "nul")
                out[keys[1]] = over.get(f"input_{fn}_axis", "nul")
        if n == 1 and I._has(over, "enable_hotkey") and not own.intersection(("input_enable_hotkey_btn",
                                                                                "input_enable_hotkey_axis")):
            # the Hotkey the page shows and evmapy gets (bat_input.type_hotkey): Batocera's own when the setting's
            # control has no function in the entry any more
            inputs = I.usable(p["inputs"])
            hotkey, entry = I.type_hotkey(inputs, over), inputs.get("hotkey")
            if hotkey is not None and (entry is None or I._phys(hotkey) != I._phys(entry)):
                # batocera-launch sets only a button (player 1's hotkey); "nul" so the entry's does not stay either
                out["input_enable_hotkey_btn"] = str(hotkey["id"]) if hotkey["type"] == "button" else "nul"
    return out


# ------------------------------------------------------------------------------------------ evmapy
def _keys_files(system, emulator, rom):
    """The keys files batocera-launch merges before hotkeys.keys, in its order (devices/evmapy.py)."""
    rom_keys = os.path.join(rom, "padto.keys") if os.path.isdir(rom) else rom.rstrip("/") + ".keys"
    return [rom_keys] + [os.path.join(EVMAPY_DIR, f) for f in (f"{system}.keys", f"{emulator}.keys", "any.keys")] + \
        [os.path.join(EVMAPY_SHARE, f) for f in (f"{system}.{emulator}.keys", f"{system}.keys", f"{emulator}.keys",
                                                 "any.keys")]


def trigger_key(trigger):
    """How evmapy's merge tells triggers apart: the names sorted and joined with '-'."""
    return "-".join(sorted(trigger)) if isinstance(trigger, list) else str(trigger)


def other_triggers(files):
    """The player 1 triggers that these keys files name (the first file naming one wins in evmapy's merge)."""
    out = set()
    for path in files:
        if os.path.isfile(path):
            for a in I._parse_actions(path):
                if isinstance(a.get("trigger"), (list, str)):
                    out.add(trigger_key(a["trigger"]))
    return out


def evmapy_actions(inputs, over, actions):
    """{trigger key: action} that make evmapy do, for player 1, what this type's Hotkey and pairs say, where
    hotkeys.keys (actions) says something else. inputs: player 1's entry, as evmapy names its inputs."""
    inputs = I.usable(inputs)
    entry_hotkey = inputs.get("hotkey")
    _, hotkey, pairs = I.type_view(inputs, over, actions)
    stock = I.type_pairs(inputs, entry_hotkey, {}, actions)
    out = {}

    def put(trigger, key):
        out[trigger_key(trigger)] = {"trigger": list(trigger), "type": "key", "target": [key] if key else []}
    same = (hotkey is None and entry_hotkey is None) or (
        hotkey is not None and entry_hotkey is not None and I._phys(hotkey) == I._phys(entry_hotkey))
    if same:
        if pairs == stock:
            return out
        done = set()
        for a in actions:
            pair = I.pair_of(a)
            if not pair or pair[0] not in inputs:
                continue
            p = I._phys(inputs[pair[0]])
            if pairs.get(p) != stock.get(p):
                # the first of hotkeys.keys' triggers on that input does it now, any other one nothing
                put(a["trigger"], pairs.get(p) if p not in done else None)
            done.add(p)
        for p, key in pairs.items():
            name = I.name_for(inputs, p)
            if p not in done and name:
                put(["hotkey", name], key)
        return out
    # Hotkey is another button for this type: every pair of hotkeys.keys off, and the type's on its Hotkey (which has
    # a name: type_hotkey gives Batocera's own Hotkey for a control evmapy cannot name)
    hname = I.name_for(inputs, I._phys(hotkey)) if hotkey is not None else None
    if hname is None:
        log.warning("game layer: player 1's Hotkey has no function in EmulationStation; its hotkeys stay Batocera's")
        return out
    for a in actions:
        trig = a.get("trigger")
        if isinstance(trig, list) and len(trig) == 2 and "hotkey" in trig:
            put(trig, None)
    for p, key in pairs.items():
        name = I.name_for(inputs, p)
        if name and name != hname:
            put([hname, name], key)
    return out


# ------------------------------------------------------------------------------------------ writing and removing
def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _write_note(note):
    tmp = NOTE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(note, f)
    os.replace(tmp, NOTE)


def _put(path, data, note):
    """Write a new file (never one that exists), noting it and the folders made for it first."""
    made, d = [], os.path.dirname(path)
    while not os.path.isdir(d):
        made.append(d)
        d = os.path.dirname(d)
    note["dirs"] = made + note["dirs"]
    note["files"].append({"path": path, "sha256": _sha(data)})
    _write_note(note)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "xb") as f:
        f.write(data)
    os.chmod(path, 0o644)


def end():
    """Remove what the last start wrote (see the module's docstring). Returns how many files went."""
    try:
        with open(NOTE, encoding="utf-8") as f:
            note = json.load(f)
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        note = {}
    gone = 0
    for item in note.get("files", []) if isinstance(note, dict) else []:
        try:
            path = item["path"]
            with open(path, "rb") as f:
                if _sha(f.read()) != item["sha256"]:
                    log.warning("game layer: %s changed during the game; it was left alone", path)
                    continue
            os.remove(path)
            gone += 1
        except FileNotFoundError:
            pass
        except (OSError, KeyError, TypeError) as ex:
            log.warning("game layer: cannot remove %s: %s", item, ex)
    for d in note.get("dirs", []) if isinstance(note, dict) else []:
        try:
            os.rmdir(d)                      # only when empty
        except (OSError, TypeError):
            pass
    os.remove(NOTE)
    return gone


def start(pid, system, emulator, core, rom):
    if end():
        log.info("game layer: removed what an earlier game left")
    types = I.controller_types()
    if not types:
        return
    args = _launcher_args(pid)
    if args is None:
        log.warning("game layer: the game hook's parent is not batocera-launch; the settings per controller type "
                    "are not used in this game")
        return
    rom = args.get("-rom") or rom
    system = args.get("-system") or system
    plist = players(args, types)
    note, said = {"files": [], "dirs": []}, []
    # RetroArch (only for games RetroArch runs: other emulators never read these files)
    lines = ra_lines(plist, types, own_settings(system, rom)) if bat_games.is_retroarch(emulator, core) else {}
    if lines:
        cands = _ra_files(system, rom)
        free = next((c for c in dict.fromkeys([cands[2], cands[1], cands[4], cands[3]]) if not os.path.lexists(c)),
                    None)
        if free is None:
            log.warning("game layer: every per-game RetroArch file of this game is the user's own; the settings per "
                        "controller type are not used in it")
        else:
            body = HEADER + "".join(f'{k} = "{v}"\n' for k, v in lines.items())
            _put(free, body.encode("utf-8"), note)
            said.append(f"{len(lines)} RetroArch settings in {free}")
    # evmapy: player 1's pairs
    p1 = next((p for p in plist if p["n"] == 1), None)
    over1 = types.get(p1["type"]) if p1 else None
    if over1:
        files = _keys_files(system, emulator, rom)
        acts = evmapy_actions(p1["inputs"], over1, I.hotkey_actions())
        skip = other_triggers(files)
        acts = [a for k, a in acts.items() if k not in skip]
        if acts:
            slots = [os.path.join(EVMAPY_DIR, f) for f in ("any.keys", f"{emulator}.keys", f"{system}.keys")]
            free = next((s for s in slots if not os.path.lexists(s)), None)
            if free is None:
                log.warning("game layer: every keys file evmapy could take is the user's own; player 1's hotkeys stay "
                            "Batocera's")
            else:
                _put(free, (json.dumps({"actions_player1": acts}, indent=2) + "\n").encode("utf-8"), note)
                said.append(f"{len(acts)} hotkey triggers for player 1 in {free}")
    if said:
        who = ", ".join(f"player {p['n']} {p['type'].strip()!r}" for p in plist if p["type"])
        log.info("game layer for %s (%s): %s", system, who, "; ".join(said))


def main(argv):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s retropie-web: %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    try:
        if len(argv) >= 7 and argv[1] == "start":
            start(argv[2], argv[3], argv[4], argv[5], argv[6])
        elif len(argv) >= 2 and argv[1] == "end":
            if end():
                log.info("game layer: removed")
        else:
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
    except Exception:                        # never in the game's way
        log.exception("game layer: %s failed", argv[1])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
