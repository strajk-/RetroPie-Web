#!/bin/bash
# The Batocera side of installing the web panel from the arcade's boot drive (its SD card, or a PC's USB stick or
# disk), for people who would rather not use SSH: what tools/sd-card.sh is on RetroPie.
#
# On a PC, install.cmd / install.sh put the release on the drive's BATOCERA partition (folder retropie-web/, which
# is /boot/retropie-web on the arcade) and a small /boot/postshare.sh that runs this script. Batocera runs
# /boot/postshare.sh at every start, once /userdata is mounted (S12populateshare). Then:
#
#   sd-card.sh boot      (from /boot/postshare.sh) copies the release to /userdata and starts the next step in the
#                        background, so the start goes on as usual; a postshare.sh of the user's own, if there was
#                        one, still runs right after it
#   sd-card.sh install   waits for the network, runs batocera/install.sh, says on the screen how it went (with the
#                        panel's address), then takes itself and the release off the drive again, putting back the
#                        user's own postshare.sh. If it fails (no internet?) it tries again at the next start, three
#                        times in all, and leaves its log on the drive (retropie-web-install.log).
# Its log: /userdata/system/logs/retropie-web-install.log.
set -u
umask 022

BOOT=/boot
CARD=$BOOT/retropie-web                  # the release, as the PC put it there
HOOK=$BOOT/postshare.sh
HOOK_MARK="# RetroPie-Web: installs the web panel"
CARD_LOG=$BOOT/retropie-web-install.log
BASE=/userdata/system/retropie-web
STAGE=$BASE/card                         # the release, copied from the drive (on /userdata, Unix line endings)
TRIES_FILE=$BASE/card-tries
TRIES=3
LOG=/userdata/system/logs/retropie-web-install.log
ES=http://127.0.0.1:1234

boot_rw() { mount -o remount,rw "$BOOT" 2>/dev/null; }
boot_ro() { sync; mount -o remount,ro "$BOOT" 2>/dev/null || true; }

# ---------------------------------------------------------------------------------------------- at the start
boot_stage() {
  [ -f "$CARD/batocera/install.sh" ] || return 0
  mkdir -p "$BASE" "$(dirname "$LOG")"
  rm -rf "$STAGE.new"
  if ! { mkdir -p "$STAGE.new" && cp -R "$CARD/." "$STAGE.new/"; }; then
    echo "$(date '+%F %T') copying the web panel from $CARD failed (is /userdata full?)" >>"$LOG"
    rm -rf "$STAGE.new"
    return 0
  fi
  # Windows line endings, if anything on the PC added them, out of the text files
  find "$STAGE.new" -type f -exec env LC_ALL=C grep -Iq . {} \; -exec sed -i 's/\r$//' {} +
  rm -rf "$STAGE" && mv "$STAGE.new" "$STAGE"
  # in a session of its own: the start-up goes on (and EmulationStation comes up) while it waits for the network
  setsid -f /bin/bash "$STAGE/batocera/bin/sd-card.sh" install </dev/null >>"$LOG" 2>&1
  return 0
}

# ---------------------------------------------------------------------------------------------- in the background
online() { curl -fsI --max-time 8 https://github.com >/dev/null 2>&1; }
es_up() { [ "$(curl -s -o /dev/null -m 3 -w '%{http_code}' "$ES/caps" 2>/dev/null)" = 200 ]; }
in_game() { [ "$(curl -s -o /dev/null -m 3 -w '%{http_code}' "$ES/runningGame" 2>/dev/null)" = 200 ]; }

# say ROUTE TEXT: EmulationStation shows TEXT, a notification (/notify) or a message box with OK (/messagebox).
# It waits until EmulationStation runs (up to 5 minutes) and, for the message box, until no game runs.
say_on_screen() {
  local i
  for i in $(seq 1 100); do es_up && break; sleep 3; done
  es_up || return 0
  if [ "$1" = /messagebox ]; then
    for i in $(seq 1 1200); do in_game || break; sleep 3; done
  elif in_game; then
    return 0
  fi
  curl -s -o /dev/null -m 10 -H 'Content-Type: text/plain; charset=utf-8' --data-binary "$2" "$ES$1" || true
}

unhook() {         # the hook and the release off the drive; the user's own postshare.sh back
  boot_rw || { echo "could not write to $BOOT: remove postshare.sh and retropie-web/ from the drive by hand"; return 1; }
  if [ -f "$CARD/postshare.sh.before" ]; then
    mv -f "$CARD/postshare.sh.before" "$HOOK"
  elif [ -f "$HOOK" ] && grep -qF "$HOOK_MARK" "$HOOK"; then
    rm -f "$HOOK"
  fi
  rm -rf "$CARD"
  [ "${1:-}" = keep-log ] || rm -f "$CARD_LOG"
  boot_ro
}

install_stage() {
  local tries rc ip url options=() text notifier
  tries=$(cat "$TRIES_FILE" 2>/dev/null || echo 0)
  tries=$((tries + 1))
  echo "$tries" > "$TRIES_FILE"
  echo
  echo "==== $(date '+%F %T') installing the web panel from the boot drive (try $tries of $TRIES)"
  say_on_screen /notify "Installing the web panel (RetroPie-Web) in the background: a few minutes. Please leave the arcade on." &
  notifier=$!
  # once the start-up is through (its last step starts Batocera's services, which the installer adds the panel to)
  for _ in $(seq 1 120); do grep -q 'S99userservices - started' /var/run/boot.log 2>/dev/null && break; sleep 2; done
  if ! online; then
    echo "waiting for the network..."
    for _ in $(seq 1 60); do online && break; sleep 5; done
  fi
  if online; then
    [ -f "$STAGE/options" ] && read -r -a options < "$STAGE/options"
    rm -f "$STAGE/options" "$STAGE/postshare.sh.before"
    bash "$STAGE/batocera/install.sh" --yes "${options[@]+"${options[@]}"}" 2>&1 | sed -u 's/\x1b\[[0-9;]*m//g'
    rc=${PIPESTATUS[0]}
  else
    echo "The arcade has no internet connection, which the installation needs (EmulationStation: Network"
    echo "Settings, or plug in a network cable)."
    rc=1
  fi
  kill "$notifier" 2>/dev/null   # (still waiting for EmulationStation: no need to say it any more)
  if [ "$rc" = 0 ]; then
    unhook
    rm -rf "$STAGE" "$TRIES_FILE"
    ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
    url="http://${ip:-$(hostname).local}/"
    echo "==== $(date '+%F %T') done: $url"
    text="The web panel (RetroPie-Web) is installed.

Open it in a browser on a phone, tablet or PC in the same network:  $url

Sign in as admin with the password admin (unless you had the panel before); you then choose your own.
Ports > Web Panel shows the address again, with a QR code."
  elif [ "$tries" -lt "$TRIES" ]; then
    echo "==== $(date '+%F %T') failed (exit code $rc): trying again at the next start"
    boot_rw && { tail -200 "$LOG" > "$CARD_LOG"; boot_ro; }
    text="The web panel (RetroPie-Web) could not be installed this time (exit code $rc). It tries again at the next start.

Does the arcade have internet? The drive's retropie-web-install.log says what went wrong."
  else
    echo "==== $(date '+%F %T') failed (exit code $rc) $tries times: giving up"
    boot_rw && { tail -200 "$LOG" > "$CARD_LOG"; boot_ro; }
    unhook keep-log
    rm -rf "$STAGE" "$TRIES_FILE"
    text="The web panel (RetroPie-Web) could not be installed, $TRIES times (exit code $rc). It does not try again.

The drive's retropie-web-install.log says what went wrong. Install it over the network from a PC instead."
  fi
  say_on_screen /messagebox "$text"
}

case "${1:-}" in
  boot)    boot_stage ;;
  install) install_stage ;;
  *)       sed -n '2,/^set -u/p' "$0" | sed '$d; s/^# \{0,1\}//' >&2; exit 2 ;;
esac
exit 0
