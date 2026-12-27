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
FFOPTS=$(ffmpeg -hide_banner -h full 2>/dev/null)
STATS=$(grep -q -- "^ *-stats_period " <<<"$FFOPTS" && echo "-stats_period 2")
# Each captured frame is handed on at once with its own capture time, and converted in one filter thread. ffmpeg's
# default (a constant rate padded with duplicate frames, and frames handed between several filter threads) made them
# leave the Pi unevenly, which a TV box showing each frame as it comes turned into judder (measured 2026-12-27 on a
# Pi 4: frames more than 4 ms off fell from about 25% to 8%). ffmpeg 5.1 and newer call the option -fps_mode, older
# ones -vsync (the same "passthrough"); an ffmpeg that has neither, or no -filter_threads, keeps its default.
PASS=""
if grep -q -- "^ *-fps_mode" <<<"$FFOPTS"; then PASS="-fps_mode passthrough"
elif grep -q -- "^ *-vsync " <<<"$FFOPTS"; then PASS="-vsync passthrough"; fi
FILTER1=$(grep -q -- "^ *-filter_threads " <<<"$FFOPTS" && echo "-filter_threads 1")

# IMPORTANT: opening the display device while nobody owns it (DRM master) makes US the owner. That happens
# for a few seconds whenever a game starts or exits; grabbing it then made RetroArch fail to start and
# EmulationStation unable to come back (2026-12-15). So only open it while ES or a game owns the screen.
# its debugfs folder tells who owns the screen (matched by the device name, else the first vc4 one)
DEVNAME=$(basename "$(readlink -f "/sys/class/drm/${DEV##*/}/device")")
DRI_DEBUG=$(for d in /sys/kernel/debug/dri/*/; do grep -q "dev=$DEVNAME " "${d}name" 2>/dev/null && { echo "$d"; break; }; done)
[ -n "$DRI_DEBUG" ] || DRI_DEBUG=$(for d in /sys/kernel/debug/dri/*/; do grep -q "^vc4 " "${d}name" 2>/dev/null && { echo "$d"; break; }; done)
display_owner() {   # the program that owns the screen (cut to 15 letters: emulationstatio, retroarch), if any
  awk 'NR > 1 && $4 == "y" && $1 != "ffmpeg" { print $1; exit }' "${DRI_DEBUG}clients" 2>/dev/null
}
display_owned() { [ -n "$(display_owner)" ]; }
# until one program has owned the screen for a moment (0.6 s: a starting game could still let go of it); sets OWNER
wait_for_owner() {
  local who seen=0
  OWNER=""
  while true; do
    who=$(display_owner)
    if [ -n "$who" ] && [ "$who" = "$OWNER" ]; then seen=$((seen + 1)); else seen=0; OWNER=$who; fi
    [ "$seen" -ge 3 ] && return
    sleep 0.2
  done
}

# The format of each program's screen, once probed (probing is a second ffmpeg run, about a second on a Pi 4):
# "<program> <format> <width> <height>". Forgotten when a capture with it fails at once.
FORMATS=/run/arcade-capture.formats
known_format() { awk -v o="$1" '$1 == o { print $2, $3, $4; exit }' "$FORMATS" 2>/dev/null; }
keep_format() { { grep -v "^$1 " "$FORMATS" 2>/dev/null; echo "$*"; } > "$FORMATS.new"; mv -f "$FORMATS.new" "$FORMATS"; }
forget_format() { { grep -v "^$1 " "$FORMATS" 2>/dev/null; } > "$FORMATS.new"; mv -f "$FORMATS.new" "$FORMATS"; }

# prints: <pixel format> <width> <height>, or nothing when the screen could not be read
probe() {
  local line fmt w h
  line=$(timeout 4 ffmpeg -hide_banner -loglevel info -nostdin -f kmsgrab -device $DEV -i - -t 0.3 -f null - 2>&1 \
         | sed -n "s/.*Template framebuffer is [0-9]*: \([0-9]*\)x\([0-9]*\) format \([0-9a-f]*\) .*/\3 \1 \2/p" | head -1)
  set -- $line
  [ -n "$1" ] || return 0
  case "$1" in
    34325258) fmt=bgr0 ;;   # XR24 (hex fourcc)
    *)        fmt=bgra ;;   # AR24 / anything else
  esac
  w=${2:-640}; h=${3:-480}
  echo "$fmt $w $h"
}

# sleep up to $1 seconds, or until ffmpeg (the only other background job) ends
pause() {
  sleep "$1" & local timer=$!
  wait -n 2>/dev/null
  kill "$timer" 2>/dev/null; wait "$timer" 2>/dev/null
  return 0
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
  KNOWN=$(known_format "$OWNER")
  if [ -n "$KNOWN" ]; then
    read -r FMT W H <<<"$KNOWN"
  else
    FOUND=$(probe)
    [ -n "$FOUND" ] && keep_format "$OWNER" $FOUND
    read -r FMT W H <<<"${FOUND:-bgra 640 480}"
    display_owned || continue                 # it let go of the screen meanwhile: never open it unowned
  fi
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
  ffmpeg -hide_banner -loglevel warning -nostdin -xerror -progress "$PROGRESS" $STATS $FILTER1 \
    "${AUDIO_IN[@]}" \
    -thread_queue_size 64 -f kmsgrab -device $DEV -framerate "$ARCADE_FPS" -i - \
    -map $V:v $PASS \
    -vf "hwdownload,format=$FMT,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p" \
    -c:v libx264 -preset ultrafast -tune zerolatency -profile:v baseline -b:v $BR -maxrate $BR -bufsize 1M -g "$ARCADE_FPS" -threads 2 \
    "${AUDIO_OUT[@]}" \
    -flush_packets 1 \
    -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:8554/arcade" &
  FF=$!
  STARTED=$SECONDS
  # Watchdog: if no new screen frames arrive for ~6 s, restart (re-probes the screen format). It waits on ffmpeg
  # and a timer together: a capture that ends (a game starting or exiting) is replaced at once, not seconds later.
  pause 5; last=-1; stale=0
  while kill -0 "$FF" 2>/dev/null; do
    pause 2
    kill -0 "$FF" 2>/dev/null || break
    now=$(real_frames)
    if [ "$now" -le "$last" ]; then stale=$((stale + 1)); else stale=0; fi
    last=$now
    if [ "$stale" -ge 3 ]; then
      echo "watchdog: screen capture stalled, restarting"
      kill -INT "$FF" 2>/dev/null; sleep 3; kill -KILL "$FF" 2>/dev/null
    fi
  done
  wait "$FF" 2>/dev/null
  # a remembered format that did not work (no frames at all, at once): probe it again next time
  if [ -n "$KNOWN" ] && [ $((SECONDS - STARTED)) -lt 5 ] && [ "$(real_frames)" -le 0 ]; then forget_format "$OWNER"; fi
  sleep 0.2
done
