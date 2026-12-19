"""A controller on this PC, played into an Android device or emulator as an Xbox Wireless Controller.

The Android emulator does not pass on the PC's game controllers. This reads one through XInput (any Xbox 360 or
Xbox One controller, wired or wireless, stays in Windows as it is) and plays it into Android through Android's own
`hid` tool (adb shell hid -), as the virtual controller Android's compatibility tests use: an Xbox One S over
Bluetooth (045e:02fd). Android, and the app's browser view, see a real gamepad.

usage: python xbox_to_android.py [--serial emulator-5554] [--pad 0] [--test]
  --pad N    which XInput controller (0-3); default: the first one connected
  --test     no controller: press A, move the left stick, press D-pad down, then stop (for checking the chain)
Stop with Ctrl+C: the virtual controller goes away with it.

The report descriptor and report layout are from AOSP CTS, tests/tests/hardware/res/raw/
microsoft_xboxones_register.json and its key/motion test files (Apache License 2.0). Windows only (XInput).
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time

DESCRIPTOR = [
    0x05, 0x01, 0x09, 0x05, 0xa1, 0x01, 0x85, 0x01, 0x09, 0x01, 0xa1, 0x00, 0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x27,
    0xff, 0xff, 0x00, 0x00, 0x95, 0x02, 0x75, 0x10, 0x81, 0x02, 0xc0, 0x09, 0x01, 0xa1, 0x00, 0x09, 0x32, 0x09, 0x35,
    0x15, 0x00, 0x27, 0xff, 0xff, 0x00, 0x00, 0x95, 0x02, 0x75, 0x10, 0x81, 0x02, 0xc0, 0x05, 0x02, 0x09, 0xc5, 0x15,
    0x00, 0x26, 0xff, 0x03, 0x95, 0x01, 0x75, 0x0a, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75, 0x06, 0x95, 0x01, 0x81,
    0x03, 0x05, 0x02, 0x09, 0xc4, 0x15, 0x00, 0x26, 0xff, 0x03, 0x95, 0x01, 0x75, 0x0a, 0x81, 0x02, 0x15, 0x00, 0x25,
    0x00, 0x75, 0x06, 0x95, 0x01, 0x81, 0x03, 0x05, 0x01, 0x09, 0x39, 0x15, 0x01, 0x25, 0x08, 0x35, 0x00, 0x46, 0x3b,
    0x01, 0x66, 0x14, 0x00, 0x75, 0x04, 0x95, 0x01, 0x81, 0x42, 0x75, 0x04, 0x95, 0x01, 0x15, 0x00, 0x25, 0x00, 0x35,
    0x00, 0x45, 0x00, 0x65, 0x00, 0x81, 0x03, 0x05, 0x09, 0x19, 0x01, 0x29, 0x0f, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01,
    0x95, 0x0f, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75, 0x01, 0x95, 0x01, 0x81, 0x03, 0x05, 0x0c, 0x0a, 0x24, 0x02,
    0x15, 0x00, 0x25, 0x01, 0x95, 0x01, 0x75, 0x01, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75, 0x07, 0x95, 0x01, 0x81,
    0x03, 0x05, 0x0c, 0x09, 0x01, 0x85, 0x02, 0xa1, 0x01, 0x05, 0x0c, 0x0a, 0x23, 0x02, 0x15, 0x00, 0x25, 0x01, 0x95,
    0x01, 0x75, 0x01, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75, 0x07, 0x95, 0x01, 0x81, 0x03, 0xc0, 0x05, 0x0f, 0x09,
    0x21, 0x85, 0x03, 0xa1, 0x02, 0x09, 0x97, 0x15, 0x00, 0x25, 0x01, 0x75, 0x04, 0x95, 0x01, 0x91, 0x02, 0x15, 0x00,
    0x25, 0x00, 0x75, 0x04, 0x95, 0x01, 0x91, 0x03, 0x09, 0x70, 0x15, 0x00, 0x25, 0x64, 0x75, 0x08, 0x95, 0x04, 0x91,
    0x02, 0x09, 0x50, 0x66, 0x01, 0x10, 0x55, 0x0e, 0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x91, 0x02,
    0x09, 0xa7, 0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x91, 0x02, 0x65, 0x00, 0x55, 0x00, 0x09, 0x7c,
    0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x91, 0x02, 0xc0, 0x05, 0x06, 0x09, 0x20, 0x85, 0x04, 0x15,
    0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02, 0xc0,
]

# XInput (XINPUT_GAMEPAD.wButtons)
UP, DOWN, LEFT, RIGHT = 0x0001, 0x0002, 0x0004, 0x0008
START, BACK, THUMB_L, THUMB_R, LB, RB, GUIDE = 0x0010, 0x0020, 0x0040, 0x0080, 0x0100, 0x0200, 0x0400
A, B, X, Y = 0x1000, 0x2000, 0x4000, 0x8000


class Gamepad(ctypes.Structure):
    _fields_ = [("buttons", ctypes.c_ushort), ("lt", ctypes.c_ubyte), ("rt", ctypes.c_ubyte),
                ("lx", ctypes.c_short), ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]


class State(ctypes.Structure):
    _fields_ = [("packet", ctypes.c_ulong), ("pad", Gamepad)]


def xinput():
    """XInputGetState, or the hidden XInputGetStateEx (ordinal 100) that also reports the Xbox button."""
    for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
        try:
            dll = ctypes.WinDLL(name)
        except OSError:
            continue
        try:
            return dll[100]
        except (AttributeError, OSError):
            return dll.XInputGetState
    sys.exit("XInput is not available on this PC")


def report(p):
    """The Xbox One S (Bluetooth) input report for an XInput state: report id 1, sticks as 16 bits (0..65535,
    up is small), triggers as 10 bits, the D-pad as a hat (1 up .. 8 up-left, 0 none), then the buttons."""
    b = p.buttons
    stick = lambda v: max(0, min(65535, v + 32768))
    lx, ly, rx, ry = stick(p.lx), 65535 - stick(p.ly), stick(p.rx), 65535 - stick(p.ry)
    lt, rt = p.lt * 1023 // 255, p.rt * 1023 // 255
    dx = (1 if b & RIGHT else 0) - (1 if b & LEFT else 0)
    dy = (1 if b & DOWN else 0) - (1 if b & UP else 0)
    hat = {(0, -1): 1, (1, -1): 2, (1, 0): 3, (1, 1): 4, (0, 1): 5, (-1, 1): 6, (-1, 0): 7, (-1, -1): 8}.get((dx, dy), 0)
    b1 = (1 if b & A else 0) | (2 if b & B else 0) | (8 if b & X else 0) | (16 if b & Y else 0) | \
         (64 if b & LB else 0) | (128 if b & RB else 0)
    b2 = (8 if b & START else 0) | (16 if b & GUIDE else 0) | (32 if b & THUMB_L else 0) | (64 if b & THUMB_R else 0)
    b3 = 1 if b & BACK else 0
    le = lambda v: [v & 0xff, v >> 8]
    return [1, *le(lx), *le(ly), *le(rx), *le(ry), *le(lt), *le(rt), hat, b1, b2, b3]


def adb_path():
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    exe = os.path.join(home, "platform-tools", "adb.exe")
    return exe if os.path.isfile(exe) else shutil.which("adb") or sys.exit("adb not found (set ANDROID_HOME)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--serial", default=None, help="adb device (default: the only one connected)")
    ap.add_argument("--pad", type=int, default=None, help="XInput controller 0-3 (default: the first connected)")
    ap.add_argument("--test", action="store_true", help="no controller: a short scripted test")
    args = ap.parse_args()

    cmd = [adb_path()] + (["-s", args.serial] if args.serial else []) + ["shell", "hid", "-"]
    hid = subprocess.Popen(cmd, stdin=subprocess.PIPE, text=True, bufsize=1)
    send = lambda o: (hid.stdin.write(json.dumps(o) + "\n"), hid.stdin.flush())
    send({"id": 1, "command": "register", "name": "Xbox Wireless Controller", "vid": 0x045e, "pid": 0x02fd,
          "bus": "bluetooth", "descriptor": DESCRIPTOR})
    time.sleep(1.0)
    print("virtual Xbox Wireless Controller registered", flush=True)

    if args.test:
        idle = Gamepad()
        steps = [("A", Gamepad(buttons=A)), ("release", idle), ("left stick right", Gamepad(lx=32767)),
                 ("left stick centre", idle), ("D-pad down", Gamepad(buttons=DOWN)), ("release", idle)]
        for name, p in steps:
            send({"id": 1, "command": "report", "report": report(p)})
            print("sent", name, flush=True)
            time.sleep(0.6)
        time.sleep(0.5)
        hid.stdin.close(); hid.wait()
        return

    get = xinput()
    st = State()
    pads = [args.pad] if args.pad is not None else [0, 1, 2, 3]
    pad = next((i for i in pads if get(i, ctypes.byref(st)) == 0), None)
    if pad is None:
        sys.exit("no XInput controller connected")
    print(f"forwarding XInput controller {pad}; Ctrl+C stops", flush=True)
    last, last_packet = None, None
    try:
        while True:
            if get(pad, ctypes.byref(st)) != 0:
                print("controller disconnected", flush=True)
                break
            if st.packet != last_packet:
                last_packet = st.packet
                r = report(st.pad)
                if r != last:
                    last = r
                    send({"id": 1, "command": "report", "report": r})
            time.sleep(0.004)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            hid.stdin.close()
        except OSError:
            pass
        hid.wait(timeout=5)


if __name__ == "__main__":
    main()
