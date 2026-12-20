#!/usr/bin/env python3
"""Virtual controllers inside a Batocera test VM (or any Linux with /dev/uinput and python-evdev): arcade encoders
like the DragonRise boards in a cabinet, and Xbox 360 pads with analog sticks, pressed by commands. For testing the
panel's controller pages and the cabinet controls page on a machine without a cabinet.

Each device is a uinput device with the real thing's USB ids, name and capabilities, so EmulationStation, SDL and
Batocera's controller tools take it for the real thing:
  enc   DragonRise Inc. Generic USB Joystick (0079:0006, version 0110): 12 buttons, axes X Y Z RX RY 0..255. Each
        encoder gets a USB port of its own (its "phys"), as two boards in a cabinet do: the panel tells them apart by
        name and port.
  xbox  Microsoft X-Box 360 pad (045e:028e): A B X Y LB RB Back Start Guide L3 R3, D-pad (hat), both sticks and
        triggers.

usage (in the VM, as root):  python3 vm_pads.py [--fifo /tmp/vm-pads.fifo] [--log /tmp/vm-pads.log] &
Then one command per line, written to the FIFO (echo "add enc 1.3" > /tmp/vm-pads.fifo):
  add enc [port]       plug in an encoder, on USB port 1.3, 1.4, ... unless given; answers its id (e1, e2, ...)
  add xbox             plug in an Xbox pad (x1, x2, ...)
  drop <id>            unplug it (the others keep their ids)
  tap <id> <button> [seconds]   press and let go (default 0.1 s)
  down <id> <button> / up <id> <button>   hold / let go
  axis <id> <axis> <value>      -1..1 (centre 0); triggers lt/rt 0..1
  wait <seconds>
  list                 the devices plugged in now, with their /dev/input/event node
  quit                 unplug everything and stop
Buttons: encoders b0..b11 (b0 is the first button, BTN_TRIGGER; SDL and EmulationStation count from 0 the same way),
and up/down/left/right move the stick (X/Y axes) for 0.1 s with tap. Xbox: a b x y lb rb back start guide l3 r3, and
up/down/left/right on the D-pad. Axes: encoders x y; Xbox lx ly rx ry (up is -1) and lt rt.
The answers and errors go to the log file; `list` also writes them to <log>.state.
"""
import argparse
import os
import stat
import sys
import time

from evdev import AbsInfo, UInput, ecodes as e

ENC_NAME = "DragonRise Inc.   Generic   USB  Joystick  "
ENC_KEYS = list(range(e.BTN_TRIGGER, e.BTN_TRIGGER + 12))            # 288..299, BTN_TRIGGER .. BTN_BASE6
ENC_AXES = [e.ABS_X, e.ABS_Y, e.ABS_Z, e.ABS_RX, e.ABS_RY]
XBOX_BUTTONS = {"a": e.BTN_A, "b": e.BTN_B, "x": e.BTN_X, "y": e.BTN_Y, "lb": e.BTN_TL, "rb": e.BTN_TR,
                "back": e.BTN_SELECT, "start": e.BTN_START, "guide": e.BTN_MODE, "l3": e.BTN_THUMBL, "r3": e.BTN_THUMBR}
XBOX_STICKS = {"lx": e.ABS_X, "ly": e.ABS_Y, "rx": e.ABS_RX, "ry": e.ABS_RY}
XBOX_TRIGGERS = {"lt": e.ABS_Z, "rt": e.ABS_RZ}
DIRS = {"up": (1, -1), "down": (1, 1), "left": (0, -1), "right": (0, 1)}   # (axis index or hat, direction)


class Device:
    def __init__(self, ident, kind, port=None):
        self.id, self.kind, self.port = ident, kind, port
        if kind == "enc":
            centre = AbsInfo(value=127, min=0, max=255, fuzz=0, flat=15, resolution=0)
            caps = {e.EV_KEY: ENC_KEYS, e.EV_ABS: [(a, centre) for a in ENC_AXES], e.EV_MSC: [e.MSC_SCAN]}
            self.ui = UInput(caps, name=ENC_NAME, vendor=0x0079, product=0x0006, version=0x0110, bustype=e.BUS_USB,
                             phys=f"usb-0000:00:14.0-{port}/input0")
        else:
            stick = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
            trig = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
            hat = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)
            caps = {e.EV_KEY: list(XBOX_BUTTONS.values()),
                    e.EV_ABS: [(e.ABS_X, stick), (e.ABS_Y, stick), (e.ABS_RX, stick), (e.ABS_RY, stick),
                               (e.ABS_Z, trig), (e.ABS_RZ, trig), (e.ABS_HAT0X, hat), (e.ABS_HAT0Y, hat)]}
            self.ui = UInput(caps, name="Microsoft X-Box 360 pad", vendor=0x045E, product=0x028E, version=0x0114,
                             bustype=e.BUS_USB, phys=f"usb-0000:00:14.0-{port}/input0")

    def node(self):
        return self.ui.device.path if self.ui.device else "?"

    def key(self, button, down):
        if self.kind == "enc":
            if button in DIRS:
                axis, d = DIRS[button]
                return self.abs(ENC_AXES[axis], (127 + 128 * d if d > 0 else 0) if down else 127)
            if not (button.startswith("b") and button[1:].isdigit() and int(button[1:]) < 12):
                raise ValueError(f"no button {button} on an encoder (b0..b11, up/down/left/right)")
            code = ENC_KEYS[int(button[1:])]
            self.ui.write(e.EV_MSC, e.MSC_SCAN, 0x90001 + int(button[1:]))
        else:
            if button in DIRS:
                axis, d = DIRS[button]
                return self.abs(e.ABS_HAT0Y if axis else e.ABS_HAT0X, d if down else 0)
            if button not in XBOX_BUTTONS:
                raise ValueError(f"no button {button} on an Xbox pad ({' '.join(XBOX_BUTTONS)}, up/down/left/right)")
            code = XBOX_BUTTONS[button]
        self.ui.write(e.EV_KEY, code, 1 if down else 0)
        self.ui.syn()

    def abs(self, code, value):
        self.ui.write(e.EV_ABS, code, int(value))
        self.ui.syn()

    def axis(self, name, value):
        v = max(-1.0, min(1.0, float(value)))
        if self.kind == "enc":
            if name not in ("x", "y"):
                raise ValueError("encoder axes: x y")
            return self.abs(ENC_AXES[0 if name == "x" else 1], round(127.5 + v * 127.5) if v else 127)
        if name in XBOX_STICKS:
            return self.abs(XBOX_STICKS[name], round(v * 32767))
        if name in XBOX_TRIGGERS:
            return self.abs(XBOX_TRIGGERS[name], round(max(0.0, v) * 255))
        raise ValueError(f"Xbox axes: {' '.join(XBOX_STICKS)} {' '.join(XBOX_TRIGGERS)}")

    def close(self):
        self.ui.close()


class Pads:
    def __init__(self, log):
        self.devices, self.log, self.count = {}, log, {"enc": 0, "xbox": 0}

    def say(self, text):
        with open(self.log, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")

    def free_port(self):
        used = {d.port for d in self.devices.values()}
        n = 3
        while f"1.{n}" in used:
            n += 1
        return f"1.{n}"

    def run(self, line):
        words = line.split()
        if not words:
            return True
        cmd, args = words[0], words[1:]
        if cmd == "quit":
            return False
        if cmd == "add":
            kind = args[0] if args else "enc"
            if kind not in self.count:
                raise ValueError("add enc [port] | add xbox")
            port = args[1] if len(args) > 1 else self.free_port()
            self.count[kind] += 1
            ident = ("e" if kind == "enc" else "x") + str(self.count[kind])
            dev = self.devices[ident] = Device(ident, kind, port)
            time.sleep(0.2)                                  # udev names the node
            self.say(f"ok add {ident} {kind} port {port} {dev.node()}")
        elif cmd == "drop":
            self.devices.pop(args[0]).close()
            self.say(f"ok drop {args[0]}")
        elif cmd in ("tap", "down", "up"):
            dev, button = self.devices[args[0]], args[1]
            if cmd == "tap":
                dev.key(button, True)
                time.sleep(float(args[2]) if len(args) > 2 else 0.1)
                dev.key(button, False)
            else:
                dev.key(button, cmd == "down")
            self.say(f"ok {line.strip()}")
        elif cmd == "axis":
            self.devices[args[0]].axis(args[1], args[2])
            self.say(f"ok {line.strip()}")
        elif cmd == "wait":
            time.sleep(float(args[0]))
        elif cmd == "list":
            rows = [f"{d.id} {d.kind} port {d.port} {d.node()}" for d in self.devices.values()]
            with open(self.log + ".state", "w") as f:
                f.write("\n".join(rows) + ("\n" if rows else ""))
            self.say("ok list: " + ("; ".join(rows) or "nothing plugged in"))
        else:
            raise ValueError(f"unknown command {cmd}")
        return True

    def close(self):
        for d in self.devices.values():
            d.close()
        self.devices.clear()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fifo", default="/tmp/vm-pads.fifo")
    ap.add_argument("--log", default="/tmp/vm-pads.log")
    args = ap.parse_args()
    if os.path.exists(args.fifo) and not stat.S_ISFIFO(os.stat(args.fifo).st_mode):
        sys.exit(f"{args.fifo} exists and is not a FIFO")
    if not os.path.exists(args.fifo):
        os.mkfifo(args.fifo)
    pads = Pads(args.log)
    pads.say(f"ready: write commands to {args.fifo}")
    try:
        while True:
            with open(args.fifo) as f:                       # blocks until a writer opens it
                for line in f:
                    try:
                        if not pads.run(line):
                            return
                    except Exception as err:                 # one bad command never stops the pads
                        pads.say(f"error {line.strip()}: {err}")
    finally:
        pads.close()
        pads.say("stopped")


if __name__ == "__main__":
    main()
