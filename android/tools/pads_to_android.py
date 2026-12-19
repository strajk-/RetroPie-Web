"""Several virtual Xbox controllers in an Android device or emulator, pressed by commands: for testing the panel's
controller cards (one per controller) without that many controllers on the desk.

Each controller is its own `adb shell hid -` session with the virtual Xbox Wireless Controller of xbox_to_android.py,
so one can be unplugged (its session closed) while the others stay. Android merges input devices with the same
vendor and product id and no serial number (real controllers have one) into one device, so each pad gets a product
id of its own from the pid.codes test range (1209:7361, 1209:7362, ...). Android reads those with its generic gamepad
layout (Generic.kl), where the Xbox report's Back (a consumer-page key) would be the system's Back: these pads send
Back as gamepad button 11 instead, BTN_SELECT, which that layout makes BUTTON_SELECT.

usage: python pads_to_android.py [--serial emulator-5554] [--count 2]
Then one command per line on stdin (pads count from 1):
  1 a            tap A on pad 1 (down, a short wait, up); buttons: a b x y lb rb start back guide l3 r3
                 up down left right (the D-pad)
  1 a down       hold it (and "1 a up" to let go)
  2 lx 1         left stick of pad 2 fully right (lx ly rx ry: -1..1, up is -1); "2 lx 0" centres it
  2 lt 1         a trigger (lt rt: 0..1)
  add            plug in one more pad
  drop 2         unplug pad 2 (the other pads keep their numbers)
  wait 0.5       pause (seconds)
  quit
Every command answers "ok ..." on stdout once sent.
"""
import argparse
import json
import subprocess
import sys
import time

from xbox_to_android import DESCRIPTOR, A, B, X, Y, LB, RB, START, BACK, GUIDE, THUMB_L, THUMB_R, UP, DOWN, LEFT, RIGHT, \
    Gamepad, adb_path, report

BUTTONS = {"a": A, "b": B, "x": X, "y": Y, "lb": LB, "rb": RB, "start": START, "back": BACK, "guide": GUIDE,
           "l3": THUMB_L, "r3": THUMB_R, "up": UP, "down": DOWN, "left": LEFT, "right": RIGHT}


class Pad:
    def __init__(self, cmd, n):
        self.hid = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, bufsize=1)
        self.state = Gamepad()
        self.send({"id": 1, "command": "register", "name": f"RetroPie-Web test pad {n}", "vid": 0x1209, "pid": 0x7360 + n,
                   "bus": "bluetooth", "descriptor": DESCRIPTOR})

    def send(self, o):
        self.hid.stdin.write(json.dumps(o) + "\n")
        self.hid.stdin.flush()

    def update(self):
        r = report(self.state)
        if r[-1] & 1:                     # Back: gamepad button 11 (BTN_SELECT), not the consumer page's Back
            r[-1] &= ~1
            r[-2] |= 4
        self.send({"id": 1, "command": "report", "report": r})

    def close(self):
        try:
            self.hid.stdin.close()
        except OSError:
            pass
        self.hid.wait(timeout=5)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--serial", default=None, help="adb device (default: the only one connected)")
    ap.add_argument("--count", type=int, default=2, help="pads plugged in at the start")
    args = ap.parse_args()
    cmd = [adb_path()] + (["-s", args.serial] if args.serial else []) + ["shell", "hid", "-"]
    pads = {}

    def add():
        n = max(pads, default=0) + 1
        pads[n] = Pad(cmd, n)
        return n

    for _ in range(args.count):
        add()
    time.sleep(1.5)                       # Android takes a moment to see a new controller
    print("ok pads " + " ".join(map(str, pads)), flush=True)
    for line in sys.stdin:
        w = line.split()
        if not w:
            continue
        try:
            if w[0] == "quit":
                break
            if w[0] == "wait":
                time.sleep(float(w[1]))
            elif w[0] == "add":
                n = add()
                time.sleep(1.5)
                print(f"ok added pad {n}", flush=True)
                continue
            elif w[0] == "drop":
                pads.pop(int(w[1])).close()
            else:
                p = pads[int(w[0])]
                what = w[1]
                if what in BUTTONS:
                    bit = BUTTONS[what]
                    if len(w) > 2 and w[2] in ("down", "up"):
                        p.state.buttons = p.state.buttons | bit if w[2] == "down" else p.state.buttons & ~bit
                        p.update()
                    else:
                        p.state.buttons |= bit; p.update(); time.sleep(0.15)
                        p.state.buttons &= ~bit; p.update()
                elif what in ("lx", "ly", "rx", "ry"):
                    v = max(-1.0, min(1.0, float(w[2])))
                    setattr(p.state, what, int(v * 32767) * (-1 if what in ("ly", "ry") else 1))   # report() flips y
                    p.update()
                elif what in ("lt", "rt"):
                    setattr(p.state, what, int(max(0.0, min(1.0, float(w[2]))) * 255))
                    p.update()
                else:
                    raise KeyError(what)
            print("ok " + " ".join(w), flush=True)
        except (KeyError, IndexError, ValueError) as e:
            print(f"error {line.strip()}: {e}", flush=True)
    for p in pads.values():
        p.close()


if __name__ == "__main__":
    main()
