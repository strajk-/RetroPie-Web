"""RetroArch-format config files (lines like  key = "value"), read and changed the way the cabinet controls page
does it. Shared by control.py and both platforms (platform_retropie here, bat_input on Batocera): both keep the
player and hotkey binds in files of this format. Works with Python 3.7 (RetroPie 4.8) and later."""
import os
import re

# The settings the cabinet controls page reads and writes: per platform (input_playerN_*), and in a controller
# profile (input_*, hotkeys included).
RA_FUNCS = ("up", "down", "left", "right", "a", "b", "x", "y", "l", "r", "l2", "r2", "l3", "r3", "select", "start")
HOTKEYS = ("enable_hotkey", "exit_emulator", "menu_toggle", "save_state", "load_state", "reset",
           "state_slot_increase", "state_slot_decrease", "pause_toggle", "hold_fast_forward")
SYSTEM_KEY_RE = re.compile(r"input_player[1-4]_(%s)_(btn|axis)$" % "|".join(RA_FUNCS))
PROFILE_KEY_RE = re.compile(r"input_(%s)_(btn|axis)$" % "|".join(RA_FUNCS + HOTKEYS))
SYSTEM_RE = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,31}$")


def ra_read(path):
    """key -> value of a RetroArch config file (lines like  key = "value")."""
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r'\s*([A-Za-z0-9_]+)\s*=\s*"?([^"\n]*)"?\s*$', line)
                if m:
                    values[m.group(1)] = m.group(2)
    except OSError:
        pass
    return values


def ra_update(text, changes):
    """Set keys in a RetroArch config's text: replace the line where the key is, else add it before a
    trailing #include (RetroPie keeps that last) or at the end."""
    lines = text.splitlines(keepends=True)
    found = set()
    for i, line in enumerate(lines):          # every occurrence: RetroArch uses the last one
        m = re.match(r"\s*([A-Za-z0-9_]+)\s*=", line)
        if m and m.group(1) in changes:
            lines[i] = f'{m.group(1)} = "{changes[m.group(1)]}"\n'
            found.add(m.group(1))
    todo = {k: v for k, v in changes.items() if k not in found}
    if todo:
        new = [f'{k} = "{v}"\n' for k, v in todo.items()]
        at = len(lines)
        while at > 0 and (not lines[at - 1].strip() or lines[at - 1].lstrip().startswith("#include")):
            at -= 1
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines[at:at] = new
    return "".join(lines)


def ra_rewrite(changes):
    """{path: {key: value}} -> {path: the file's new content}, for the files that really change."""
    new = dict(changes)
    for path in list(new):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        out = ra_update(text, new[path])
        if out == text:
            del new[path]
        else:
            new[path] = out.encode()
    return new


def write_like(path, data):
    """Replace a file atomically, keeping its owner and mode."""
    st = os.stat(path)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.arcade-panel.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, path)
