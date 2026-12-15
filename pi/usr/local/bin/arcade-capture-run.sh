#!/bin/bash
# Root capture loop: grabs the KMS screen + audio and publishes it to MediaMTX.
#  * The stream keeps the screen's REAL resolution (no forced scaling), only rounded to even numbers for H.264.
#  * The pixel format differs between EmulationStation (ARGB) and games (XRGB), so we probe it and restart on change.
#  * Low-latency settings: small queues, 10 ms audio chunks, no packet batching.
#  * Software (x264) encoding on purpose: the Pi's hardware encoder driver (bcm2835-codec) crashed the kernel when
#    used together with EmulationStation's hardware-decoded preview videos, which left both unusable until reboot.
# Machine settings, all optional: /etc/default/arcade-panel (see arcade-panel.example next to it).
# Lower ARCADE_FPS to 30 there if a heavy game needs the CPU.
# The AUDIO input must come before the screen input: with the screen first, ffmpeg's live-input scheduling
# starved the screen grabber to 3-5 real frames/s and padded the rest with duplicates (measured 2026-12-15).
ARCADE_FPS=60
ARCADE_USER=pi
[ -f /etc/default/arcade-panel ] && . /etc/default/arcade-panel
[ -f /etc/default/arcade-capture ] && . /etc/default/arcade-capture   # older name of the same file
export PULSE_SERVER=unix:/run/user/$(id -u "$ARCADE_USER")/pulse/native
PROGRESS=/run/arcade-capture.progress   # live counters (frames, duplicates, drops, speed)
SINK="${ARCADE_SINK:-alsa_output.platform-fe00b840.mailbox.stereo-fallback}.monitor"   # Pi 4 headphone jack
DEV="${ARCADE_DRM_DEVICE:-/dev/dri/card1}"                                              # vc4 display on a Pi 4

# IMPORTANT: opening the display device while nobody owns it (DRM master) makes US the owner. That happens
# for a few seconds whenever a game starts or exits; grabbing it then made RetroArch fail to start and
# EmulationStation unable to come back (2026-12-15). So only open it while ES or a game owns the screen.
DRI_DEBUG=$(for d in /sys/kernel/debug/dri/*/; do grep -q "^vc4 " "${d}name" 2>/dev/null && { echo "$d"; break; }; done)
display_owned() {
  awk 'NR > 1 && $4 == "y" && $1 != "ffmpeg" { found = 1 } END { exit !found }' "${DRI_DEBUG}clients" 2>/dev/null
}
wait_for_owner() {
  while true; do
    until display_owned; do sleep 0.5; done
    sleep 1.5                                  # let a starting game settle
    display_owned && return
  done
}

# prints: <pixel format> <width> <height>
probe() {
  local line fmt w h
  line=$(timeout 4 ffmpeg -hide_banner -loglevel info -nostdin -f kmsgrab -device $DEV -i - -t 0.3 -f null - 2>&1 \
         | sed -n "s/.*Template framebuffer is [0-9]*: \([0-9]*\)x\([0-9]*\) format \([0-9a-f]*\) .*/\3 \1 \2/p" | head -1)
  set -- $line
  case "$1" in
    34325258) fmt=bgr0 ;;   # XR24 (hex fourcc)
    *)        fmt=bgra ;;   # AR24 / anything else
  esac
  w=${2:-640}; h=${3:-480}
  echo "$fmt $w $h"
}

# real (non-duplicated) frames encoded so far, from ffmpeg's live progress counters
real_frames() {
  local blk f d
  blk=$(tail -n 13 "$PROGRESS" 2>/dev/null)
  f=$(sed -n "s/^frame=//p" <<<"$blk" | tail -1); d=$(sed -n "s/^dup_frames=//p" <<<"$blk" | tail -1)
  echo $(( ${f:-0} - ${d:-0} ))
}

while true; do
  wait_for_owner
  read -r FMT W H <<<"$(probe)"
  wait_for_owner
  # more pixels need more bitrate; 4 Mbit/s is plenty up to ~720p
  if [ $((W * H)) -gt 1000000 ]; then BR=8M; else BR=4M; fi
  rm -f "$PROGRESS"
  # -xerror: when a game starts or exits, the screen layer briefly has no image and the screen grabber errors out;
  # without it ffmpeg kept running on the audio input alone and the picture froze on the last frame.
  ffmpeg -hide_banner -loglevel warning -nostdin -xerror -progress "$PROGRESS" -stats_period 2 \
    -thread_queue_size 64 -fragment_size 1920 -f pulse -i "$SINK" \
    -thread_queue_size 64 -f kmsgrab -device $DEV -framerate "$ARCADE_FPS" -i - \
    -map 1:v -map 0:a \
    -vf "hwdownload,format=$FMT,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p" \
    -c:v libx264 -preset ultrafast -tune zerolatency -profile:v baseline -b:v $BR -maxrate $BR -bufsize 1M -g "$ARCADE_FPS" -threads 2 \
    -c:a libopus -application lowdelay -frame_duration 10 -b:a 96k -ar 48000 -ac 2 \
    -flush_packets 1 \
    -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:8554/arcade" &
  FF=$!
  # Watchdog: if no new screen frames arrive for ~6 s, restart (re-probes the screen format).
  sleep 5; last=-1; stale=0
  while kill -0 "$FF" 2>/dev/null; do
    sleep 2
    now=$(real_frames)
    if [ "$now" -le "$last" ]; then stale=$((stale + 1)); else stale=0; fi
    last=$now
    if [ "$stale" -ge 3 ]; then
      echo "watchdog: screen capture stalled, restarting"
      kill -INT "$FF" 2>/dev/null; sleep 3; kill -KILL "$FF" 2>/dev/null
    fi
  done
  wait "$FF" 2>/dev/null
  sleep 1
done
