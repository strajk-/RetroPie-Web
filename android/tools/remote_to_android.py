"""A TV remote for an Android device or emulator, in a small window on this PC.

The emulator's own D-pad (and this PC's keyboard) reach Android as a full keyboard, which the app treats as an
arcade controller, as it should a keyboard. A real TV remote is a device without letter keys. This plays one into
Android through Android's own `hid` tool (adb shell hid -): a Bluetooth remote with arrows, OK, Back, Home, Menu
and volume (HID consumer controls, as many remotes send them), so the app sees what it sees on a TV.

usage: python remote_to_android.py [--serial emulator-5554]          the window
       python remote_to_android.py --press up up ok back [--hold-ok]  just those presses, then stop
       python remote_to_android.py --stdin                            presses read line by line, one remote all along
In the window, this PC's keys work too while it has the focus: arrows, Enter (OK), Backspace or Esc (Back),
H (Home), M (Menu), + and - (volume). Holding a key or a button holds it on the remote (OK held: an arcade's
options on the start page). Closing the window takes the remote away.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

# HID consumer usages, the remote's buttons; Linux makes them KEY_UP ... KEY_SELECT, Android DPAD_UP ... DPAD_CENTER
KEYS = {"up": 0x42, "down": 0x43, "left": 0x44, "right": 0x45, "ok": 0x41, "back": 0x224, "home": 0x223,
        "menu": 0x40, "vol+": 0xE9, "vol-": 0xEA, "mute": 0xE2}
ORDER = list(KEYS)
# One report (id 1): which of these buttons is held, 1..11 in ORDER, 0 for none. Only these usages, listed one by
# one: a range would also declare controls such as Volume (0xE0), an axis, and Android would take the remote for
# a joystick.
DESCRIPTOR = [0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01, 0x85, 0x01, 0x15, 0x01, 0x25, len(ORDER)]
for _name in ORDER:
    DESCRIPTOR += [0x0A, KEYS[_name] & 0xFF, KEYS[_name] >> 8]      # Usage (16-bit)
DESCRIPTOR += [0x75, 0x08, 0x95, 0x01, 0x81, 0x00, 0xC0]           # 8 bits, one, Input (Data, Array); End


def adb_path():
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    exe = os.path.join(home, "platform-tools", "adb.exe")
    return exe if os.path.isfile(exe) else shutil.which("adb") or sys.exit("adb not found (set ANDROID_HOME)")


class Remote:
    def __init__(self, serial):
        cmd = [adb_path()] + (["-s", serial] if serial else []) + ["shell", "hid", "-"]
        self.hid = subprocess.Popen(cmd, stdin=subprocess.PIPE, text=True, bufsize=1)
        self.send({"id": 1, "command": "register", "name": "RetroPie-Web test remote", "vid": 0x1209, "pid": 0x7357,
                   "bus": "bluetooth", "descriptor": DESCRIPTOR})
        time.sleep(1.0)
        self.down = None

    def send(self, o):
        self.hid.stdin.write(json.dumps(o) + "\n")
        self.hid.stdin.flush()

    def press(self, name):
        if self.down == name:
            return
        if self.down:
            self.release()
        self.send({"id": 1, "command": "report", "report": [1, ORDER.index(name) + 1]})
        self.down = name

    def release(self):
        if self.down:
            self.send({"id": 1, "command": "report", "report": [1, 0]})
            self.down = None

    def close(self):
        try:
            self.release()
            self.hid.stdin.close()
        except OSError:
            pass
        self.hid.wait(timeout=5)


def window(remote):
    import tkinter as tk
    bg, btn, fg, accent = "#0f1115", "#1d2129", "#e9ecf1", "#e2483d"
    root = tk.Tk()
    root.title("TV remote")
    root.configure(bg=bg, padx=14, pady=12)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    def button(text, name, row, col, color=btn, width=6):
        b = tk.Label(root, text=text, bg=color, fg=fg, width=width, height=2, font=("Segoe UI", 11, "bold"),
                     relief="flat", cursor="hand2")
        b.grid(row=row, column=col, padx=4, pady=4)
        b.bind("<ButtonPress-1>", lambda e: remote.press(name))
        b.bind("<ButtonRelease-1>", lambda e: remote.release())

    button("Back", "back", 0, 0)
    button("Home", "home", 0, 1)
    button("Menu", "menu", 0, 2)
    button("▲", "up", 1, 1)
    button("◀", "left", 2, 0)
    button("OK", "ok", 2, 1, accent)
    button("▶", "right", 2, 2)
    button("▼", "down", 3, 1)
    button("Vol −", "vol-", 4, 0)
    button("Mute", "mute", 4, 1)
    button("Vol +", "vol+", 4, 2)
    tk.Label(root, text="Arrows · Enter = OK · Backspace / Esc = Back\nH = Home · M = Menu · + / − = volume",
             bg=bg, fg="#9aa2b0", font=("Segoe UI", 9), justify="center").grid(row=5, column=0, columnspan=3, pady=(8, 0))

    keys = {"Up": "up", "Down": "down", "Left": "left", "Right": "right", "Return": "ok", "KP_Enter": "ok",
            "BackSpace": "back", "Escape": "back", "h": "home", "H": "home", "m": "menu", "M": "menu",
            "plus": "vol+", "KP_Add": "vol+", "minus": "vol-", "KP_Subtract": "vol-"}
    held = set()

    def key_down(e):
        name = keys.get(e.keysym)
        if name and e.keysym not in held:         # Windows repeats a held key's press: only the first counts
            held.add(e.keysym)
            remote.press(name)

    def key_up(e):
        if e.keysym in held:
            held.discard(e.keysym)
            remote.release()

    root.bind("<KeyPress>", key_down)
    root.bind("<KeyRelease>", key_up)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    print("TV remote ready: use the window (it must have the focus for the keys)", flush=True)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--serial", default=None, help="adb device (default: the only one connected)")
    ap.add_argument("--press", nargs="+", choices=sorted(KEYS), help="press these, then stop (no window)")
    ap.add_argument("--hold-ok", action="store_true", help="with --press: hold OK for a second each time")
    ap.add_argument("--gap", type=float, default=0.35, help="with --press: seconds between presses")
    ap.add_argument("--stdin", action="store_true", help="press the keys named on each line read (for scripts that "
                    "need one remote all along: a remote that appears anew resets the TV's keyboard)")
    args = ap.parse_args()
    remote = Remote(args.serial)
    try:
        if args.stdin:
            print("ready", flush=True)
            for line in sys.stdin:
                for name in line.split():
                    if name in KEYS:
                        remote.press(name)
                        time.sleep(0.08)
                        remote.release()
                        time.sleep(args.gap)
                print("done", flush=True)
        elif args.press:
            for name in args.press:
                remote.press(name)
                time.sleep(1.0 if name == "ok" and args.hold_ok else 0.08)
                remote.release()
                time.sleep(args.gap)
        else:
            window(remote)
    except KeyboardInterrupt:
        pass
    finally:
        remote.close()


if __name__ == "__main__":
    main()
