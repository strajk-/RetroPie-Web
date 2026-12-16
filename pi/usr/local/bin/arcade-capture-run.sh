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
[ -f /etc/default/arcade-panel ] && . /etc/default/arcade-panel
[ -f /etc/default/arcade-capture ] && . /etc/default/arcade-capture   # older name of the same file
# the user that runs EmulationStation (and owns the sound server): set, else the owner of RetroPie's configs
ARCADE_USER=${ARCADE_USER:-$(stat -c %U /opt/retropie/configs/all 2>/dev/null || echo pi)}
PULSE_SOCKET=/run/user/$(id -u "$ARCADE_USER")/pulse/native              # PipeWire's or PulseAudio's
export PULSE_SERVER=unix:$PULSE_SOCKET
PROGRESS=/run/arcade-capture.progress   # live counters (frames, duplicates, drops, speed)
# sound: what plays on the default output (ARCADE_SINK names another output; pactl list short sinks)
if [ -n "$ARCADE_SINK" ]; then SINK="$ARCADE_SINK.monitor"; else SINK="@DEFAULT_MONITOR@"; fi
# the display: ARCADE_DRM_DEVICE, else the card with a screen connected, the Pi's vc4 first
find_display() {
  local c best=""
  for c in /sys/class/drm/card[0-9] /sys/class/drm/card[0-9][0-9]; do
    [ -e "$c" ] || continue
    if grep -qx connected "$c"-*/status 2>/dev/null; then
      case "$(readlink -f "$c/device/driver")" in
        *vc4*) echo "/dev/dri/${c##*/}"; return ;;
        *)     best=${best:-/dev/dri/${c##*/}} ;;
      esac
    fi
  done
  echo "${best:-/dev/dri/card1}"
}
DEV=${ARCADE_DRM_DEVICE:-$(find_display)}
# -stats_period (how often the progress counters are written) only exists from ffmpeg 4.4 on; older ones
# (Debian 10, the official RetroPie image) write them every half second, which suits the watchdog too
STATS=$(ffmpeg -hide_banner -h full 2>/dev/null | grep -q -- "^ *-stats_period " && echo "-stats_period 2")

# IMPORTANT: opening the display device while nobody owns it (DRM master) makes US the owner. That happens
# for a few seconds whenever a game starts or exits; grabbing it then made RetroArch fail to start and
# EmulationStation unable to come back (2026-12-15). So only open it while ES or a game owns the screen.
# its debugfs folder tells who owns the screen (matched by the device name, else the first vc4 one)
DEVNAME=$(basename "$(readlink -f "/sys/class/drm/${DEV##*/}/device")")
DRI_DEBUG=$(for d in /sys/kernel/debug/dri/*/; do grep -q "dev=$DEVNAME " "${d}name" 2>/dev/null && { echo "$d"; break; }; done)
[ -n "$DRI_DEBUG" ] || DRI_DEBUG=$(for d in /sys/kernel/debug/dri/*/; do grep -q "^vc4 " "${d}name" 2>/dev/null && { echo "$d"; break; }; done)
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
  # sound only with a sound server (PipeWire or PulseAudio); RetroPie's own images run plain ALSA: picture only
  if [ -S "$PULSE_SOCKET" ]; then
    AUDIO_IN=(-thread_queue_size 64 -fragment_size 1920 -f pulse -i "$SINK"); V=1
    AUDIO_OUT=(-map 0:a -c:a libopus -application lowdelay -frame_duration 10 -b:a 96k -ar 48000 -ac 2)
  else
    [ -z "$NOTED" ] && echo "no sound server ($PULSE_SOCKET): streaming the picture without sound" && NOTED=1
    AUDIO_IN=(); V=0; AUDIO_OUT=()
  fi
  rm -f "$PROGRESS"
  # -xerror: when a game starts or exits, the screen layer briefly has no image and the screen grabber errors out;
  # without it ffmpeg kept running on the audio input alone and the picture froze on the last frame.
  ffmpeg -hide_banner -loglevel warning -nostdin -xerror -progress "$PROGRESS" $STATS \
    "${AUDIO_IN[@]}" \
    -thread_queue_size 64 -f kmsgrab -device $DEV -framerate "$ARCADE_FPS" -i - \
    -map $V:v \
    -vf "hwdownload,format=$FMT,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p" \
    -c:v libx264 -preset ultrafast -tune zerolatency -profile:v baseline -b:v $BR -maxrate $BR -bufsize 1M -g "$ARCADE_FPS" -threads 2 \
    "${AUDIO_OUT[@]}" \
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
