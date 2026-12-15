#!/bin/bash
# The Pi 4 Wi-Fi chip dozes between packets and only wakes at router beacons (~100 ms), which adds
# ~100 ms to every other packet (web gamepad, video). A light ping to the router keeps it awake.
while true; do
  GW=$(ip route show default dev wlan0 2>/dev/null | awk "{print \$3; exit}")
  if [ -n "$GW" ]; then
    ping -i 0.05 -q -s 16 "$GW" >/dev/null 2>&1
  fi
  sleep 3
done
