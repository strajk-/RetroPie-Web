#!/bin/bash
# The stream's capture loop on Batocera: grabs the screen and the sound and publishes them to MediaMTX, which
# starts this when the first viewer comes (runOnDemand in etc/mediamtx.yml) and ends it after the last one left.
# It runs as root, as everything on Batocera does.
#  * Where Xorg draws the screen (PC images) it reads it through X (x11grab); where labwc does (Raspberry Pi
#    images) through the display driver (kmsgrab), as on RetroPie. ARCADE_CAPTURE=x11grab|kmsgrab overrides.
#    Never kmsgrab on a PC: real Intel/AMD/NVIDIA screens use tiled buffers that come out scrambled.
#  * The stream keeps the screen's real resolution, only rounded to even numbers for H.264; a resolution change
#    restarts the capture.
#  * Software (x264) encoding like on RetroPie, low-latency settings, the sound input before the screen input
#    (with the screen first, ffmpeg starved the screen grabber; measured on RetroPie).
#  * ffmpeg runs as bin/arcade-grab: Batocera's own recorder ends its recordings with pkill -f "ffmpeg.*x11grab",
#    which would end the stream's too.
# Machine settings, all optional: state/settings (see etc/settings.example). ARCADE_FPS=30 there if a heavy game
# needs the CPU.
BIN=$(cd "$(dirname "$0")" && pwd)
. "$BIN/../etc/env.sh"
ARCADE_FPS=${ARCADE_FPS:-60}
GRAB=$BIN/arcade-grab                      # a link to ffmpeg under another name (made by the installer)
[ -x "$GRAB" ] || GRAB=/usr/bin/ffmpeg
PULSE_SOCKET=/var/run/pulse/native         # PipeWire's PulseAudio socket (PipeWire runs system-wide as root)
export PULSE_SERVER=unix:$PULSE_SOCKET
PROGRESS=/run/arcade-capture.progress      # live counters (frames, duplicates, drops, speed)
# sound: what plays on the default output (ARCADE_SINK names another output; pactl list short sinks)
if [ -n "${ARCADE_SINK:-}" ]; then SINK="$ARCADE_SINK.monitor"; else SINK="@DEFAULT_MONITOR@"; fi
X_ENV=(DISPLAY=:0 XAUTHORITY=/var/lib/.Xauthority)
FF=""

# MediaMTX ends this with a signal when the last viewer has gone: end ffmpeg too (nothing else would)
stop_ffmpeg() {
  [ -n "$FF" ] || return 0
  kill -TERM "$FF" 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$FF" 2>/dev/null || break; sleep 0.2; done
  kill -KILL "$FF" 2>/dev/null
  wait "$FF" 2>/dev/null
  FF=""
}
trap 'stop_ffmpeg; exit 0' INT TERM HUP

# what draws the screen: x11grab (Xorg's server, whose program name is X), kmsgrab (labwc), or nothing yet
backend() {
  case "${ARCADE_CAPTURE:-}" in x11grab|kmsgrab) echo "$ARCADE_CAPTURE"; return ;; esac
  if pidof X >/dev/null 2>&1 || pidof Xorg >/dev/null 2>&1; then echo x11grab
  elif pidof labwc >/dev/null 2>&1; then echo kmsgrab
  fi
}

# until the screen is there: X answers (x11grab), or labwc and EmulationStation run (kmsgrab; opening the display
# device while nothing drives it could take it over); sets MODE
wait_for_display() {
  local n=0
  while true; do
    MODE=$(backend)
    case "$MODE" in
      x11grab) [ -S /tmp/.X11-unix/X0 ] && screen_size >/dev/null && return ;;
      kmsgrab) [ -e /tmp/emulationstation.ready ] && return ;;
    esac
    [ $((n % 50)) = 0 ] && echo "waiting for the screen (${MODE:-nothing draws it yet})"
    n=$((n + 1))
    sleep 0.2
  done
}

# the X screen's size, WIDTHxHEIGHT (fails while X does not answer)
screen_size() {
  env "${X_ENV[@]}" xrandr --current 2>/dev/null | sed -n 's/^Screen 0:.* current \([0-9]*\) x \([0-9]*\),.*/\1x\2/p' | grep .
}

# kmsgrab: the display device, ARCADE_DRM_DEVICE or the card with a screen connected (the Pi's vc4 first)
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

# kmsgrab: prints "<pixel format> <width> <height>" of the screen, or nothing when it could not be read
probe_kms() {
  local line fmt
  line=$(timeout 4 "$GRAB" -hide_banner -loglevel info -nostdin -f kmsgrab -device "$1" -i - -t 0.3 -f null - 2>&1 \
         | sed -n "s/.*Template framebuffer is [0-9]*: \([0-9]*\)x\([0-9]*\) format \([0-9a-f]*\) .*/\3 \1 \2/p" | head -1)
  set -- $line
  [ -n "${1:-}" ] || return 0
  case "$1" in
    34325258) fmt=bgr0 ;;   # XR24 (hex fourcc)
    *)        fmt=bgra ;;   # AR24 / anything else
  esac
  echo "$fmt ${2:-640} ${3:-480}"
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

# Each captured frame is handed on at once with its own capture time, and converted in one filter thread. ffmpeg's
# default (a constant rate padded with duplicate frames, and frames handed between several filter threads) made them
# leave the machine unevenly, which a TV box showing each frame as it comes turned into judder (measured 2026-12-27 on a
# Pi 4 with RetroPie: frames more than 4 ms off fell from about 25% to 8%). ffmpeg 5.1 and newer call the option -fps_mode, older
# ones -vsync (the same "passthrough"); an ffmpeg that has neither, or no -filter_threads, keeps its default.
# Only for the screen of a Pi (kmsgrab): X's frames (PCs) need their constant rate, see below.
FFOPTS=$("$GRAB" -hide_banner -h full 2>/dev/null)
PASS=()
if grep -q -- "^ *-fps_mode" <<<"$FFOPTS"; then PASS=(-fps_mode passthrough)
elif grep -q -- "^ *-vsync " <<<"$FFOPTS"; then PASS=(-vsync passthrough); fi
FILTER1=(); grep -q -- "^ *-filter_threads " <<<"$FFOPTS" && FILTER1=(-filter_threads 1)

NOTED=""
while true; do
  wait_for_display
  ENV=(); GLOBAL=()
  if [ "$MODE" = x11grab ]; then
    SIZE=$(screen_size) || { sleep 1; continue; }
    W=${SIZE%x*}; H=${SIZE#*x}
    ENV=("${X_ENV[@]}")
    VIDEO_IN=(-thread_queue_size 64 -f x11grab -draw_mouse 0 -framerate "$ARCADE_FPS" -i :0)
    VF="scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    # X hands out frames by the clock, and two can land on the same tick: a constant rate keeps them in order
    # (-xerror below would end the capture at the first one out of order)
    RATE=(-fps_mode cfr)
  else
    DEV=${ARCADE_DRM_DEVICE:-$(find_display)}
    FOUND=$(probe_kms "$DEV")
    read -r FMT W H <<<"${FOUND:-bgra 640 480}"
    SIZE=${W}x$H
    VIDEO_IN=(-thread_queue_size 64 -f kmsgrab -device "$DEV" -framerate "$ARCADE_FPS" -i -)
    VF="hwdownload,format=$FMT,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    RATE=("${PASS[@]}"); GLOBAL=("${FILTER1[@]}")
  fi
  # more pixels need more bitrate; 4 Mbit/s is plenty up to ~720p
  if [ $((W * H)) -gt 1000000 ]; then BR=8M; else BR=4M; fi
  if [ -S "$PULSE_SOCKET" ]; then
    AUDIO_IN=(-thread_queue_size 64 -fragment_size 1920 -f pulse -i "$SINK"); V=1
    # PipeWire's PulseAudio side hands out sound with times that can step back a little: aresample keeps them in
    # order (with -xerror, the first one out of order ended the capture)
    AUDIO_OUT=(-map 0:a -af aresample=async=1 -c:a libopus -application lowdelay -frame_duration 10 -b:a 96k -ar 48000 -ac 2)
  else
    [ -z "$NOTED" ] && echo "no sound server ($PULSE_SOCKET): streaming the picture without sound" && NOTED=1
    AUDIO_IN=(); V=0; AUDIO_OUT=()
  fi
  echo "capturing ${SIZE} at ${ARCADE_FPS} fps ($MODE)"
  rm -f "$PROGRESS"
  # -xerror: when the screen changes under the grabber (a resolution change, a game taking the display), ffmpeg
  # ends instead of streaming the sound alone over a frozen picture, and this loop starts it again.
  env "${ENV[@]}" "$GRAB" -hide_banner -loglevel warning -nostdin -xerror -progress "$PROGRESS" -stats_period 2 "${GLOBAL[@]}" \
    "${AUDIO_IN[@]}" \
    "${VIDEO_IN[@]}" \
    -map $V:v \
    -vf "$VF" "${RATE[@]}" \
    -c:v libx264 -preset ultrafast -tune zerolatency -profile:v baseline -b:v $BR -maxrate $BR -bufsize 1M -g "$ARCADE_FPS" -threads 2 \
    "${AUDIO_OUT[@]}" \
    -flush_packets 1 \
    -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:8554/arcade" &
  FF=$!
  STARTED=$SECONDS
  # Watchdog: if no new screen frames arrive for ~6 s, or the screen's size changed, restart. It waits on ffmpeg
  # and a timer together: a capture that ends is replaced at once, not seconds later.
  pause 5; last=-1; stale=0
  while kill -0 "$FF" 2>/dev/null; do
    pause 2
    kill -0 "$FF" 2>/dev/null || break
    now=$(real_frames)
    if [ "$now" -le "$last" ]; then stale=$((stale + 1)); else stale=0; fi
    last=$now
    if [ "$stale" -ge 3 ]; then
      echo "watchdog: screen capture stalled, restarting"
      stop_ffmpeg; break
    fi
    if [ "$MODE" = x11grab ] && NOW_SIZE=$(screen_size) && [ "$NOW_SIZE" != "$SIZE" ]; then
      echo "the screen changed from $SIZE to $NOW_SIZE: restarting the capture"
      stop_ffmpeg; break
    fi
  done
  [ -n "$FF" ] && wait "$FF" 2>/dev/null
  FF=""
  # a capture that ends at once again and again (no screen to read): do not spin
  [ $((SECONDS - STARTED)) -lt 5 ] && sleep 2
  sleep 0.2
done
