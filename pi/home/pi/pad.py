#!/usr/bin/env python3
# virtual DragonRise pad. usage: sudo python3 pad.py down down a wait2 b ...
import sys, time
from evdev import UInput, AbsInfo, ecodes as e
BTN = {"x":e.BTN_TRIGGER,"a":e.BTN_THUMB,"y":e.BTN_THUMB2,"b":e.BTN_TOP,
       "pageup":e.BTN_TOP2,"pagedown":e.BTN_PINKIE,"select":e.BTN_BASE,"start":e.BTN_BASE2}
AX = {"left":(e.ABS_X,0),"right":(e.ABS_X,255),"up":(e.ABS_Y,0),"down":(e.ABS_Y,255)}
cap = {e.EV_KEY: list(BTN.values()),
       e.EV_ABS: [(e.ABS_X,AbsInfo(127,0,255,0,15,0)),(e.ABS_Y,AbsInfo(127,0,255,0,15,0))]}
ui = UInput(cap, name="DragonRise Inc.   Generic   USB  Joystick  ", vendor=0x0079, product=0x0006, version=0x0110, bustype=0x03)
time.sleep(float(__import__("os").environ.get("PAD_WARMUP","3")))
for a in sys.argv[1:]:
    if a.startswith("wait"): time.sleep(float(a[4:] or 1)); continue
    if "+" in a:   # COMBO: press several buttons together, e.g. select+start
        ks = [BTN[k] for k in a.split("+")]
        for k in ks: ui.write(e.EV_KEY, k, 1); ui.syn(); time.sleep(0.05)
        time.sleep(0.3)
        for k in reversed(ks): ui.write(e.EV_KEY, k, 0); ui.syn(); time.sleep(0.05)
        time.sleep(0.6); continue
    if a in AX:
        c,v = AX[a]; ui.write(e.EV_ABS,c,v); ui.syn(); time.sleep(0.15); ui.write(e.EV_ABS,c,127); ui.syn()
    else:
        k = BTN[a]; ui.write(e.EV_KEY,k,1); ui.syn(); time.sleep(0.15); ui.write(e.EV_KEY,k,0); ui.syn()
    time.sleep(0.6)
time.sleep(0.5); ui.close()
